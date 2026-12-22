"""Authentication, MFA TOTP, password reset, and Administrator user/permission management views."""

from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta

import pyotp
from django.conf import settings
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.hashers import check_password, make_password
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, connection, transaction
from django.db.models import Q
from django.middleware.csrf import get_token
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.auth_utils import has_recent_reauth, parse_positive_int, parse_strict_bool
from apps.accounts.crypto_utils import decrypt_text, encrypt_text, get_keyring, rotate_envelope
from apps.accounts.middleware import resolve_portal_from_request
from apps.accounts.models import (
    FacultyPermission,
    LoginAttempt,
    PasswordResetRequest,
    PasswordResetRequestStatus,
    PasswordResetToken,
    TOTPBackupCode,
    User,
    UserRole,
    UserSession,
)
from apps.accounts.permissions import IsActivePortalUser, IsAdminRole
from apps.audit.models import AuditLog, Notification
from apps.audit.services import get_client_ip, record_audit, run_atomic_with_retry
from apps.masterdata.connector_service import verify_student_via_official_source
from apps.masterdata.models import StudentMasterRecord


def _count_consecutive_failures(eff_ident: str, window_start) -> int:
    """Count consecutive failed attempts since the latest successful auth on this scope within the window."""
    last_ok_id = (
        LoginAttempt.objects.filter(identifier=eff_ident, succeeded=True, created_at__gte=window_start)
        .order_by("-id")
        .values_list("id", flat=True)
        .first()
    )
    qs = LoginAttempt.objects.filter(identifier=eff_ident, succeeded=False, created_at__gte=window_start)
    if last_ok_id is not None:
        qs = qs.filter(id__gt=last_ok_id)
    return qs.count()


def _check_auth_throttle(
    request,
    *,
    scope: str,
    user: User | None = None,
    identifier: str = "",
) -> Response | None:
    """Enforce lockout and throttle only after consecutive failed attempts reach threshold."""
    ip = get_client_ip(request)
    max_failures = max(1, int(getattr(settings, "LOGIN_MAX_FAILURES", 10) or 10))
    eff_ident = f"{scope}:{user.id}" if user is not None else str(identifier or scope)
    fresh_user = User.objects.filter(id=user.id).first() if user is not None else None
    if fresh_user is not None and fresh_user.is_locked_out():
        run_atomic_with_retry(lambda: LoginAttempt.objects.create(identifier=eff_ident, ip_address=ip, succeeded=False))
        record_audit(action=f"{scope}_locked_out", request=request, actor=fresh_user, actor_identifier=eff_ident, success=False)
        return Response(
            {"detail": "Account temporarily locked due to repeated failed attempts. Try again later."},
            status=status.HTTP_429_TOO_MANY_REQUESTS,
        )

    window_start = timezone.now() - timedelta(minutes=5)
    ip_limit = max(60, max_failures * 5)
    recent_ip_failures = LoginAttempt.objects.filter(
        ip_address=ip, succeeded=False, created_at__gte=window_start
    ).count()
    recent_scope_failures = _count_consecutive_failures(eff_ident, window_start)
    if recent_ip_failures >= ip_limit or recent_scope_failures >= max_failures:
        record_audit(
            action=f"{scope}_rate_limited",
            request=request,
            actor=user,
            actor_identifier=eff_ident,
            success=False,
        )
        return Response(
            {"detail": "Too many failed verification attempts. Please try again later."},
            status=status.HTTP_429_TOO_MANY_REQUESTS,
        )
    return None


def _record_credential_failure(
    request,
    *,
    scope: str,
    user: User | None = None,
    identifier: str = "",
    audit_action: str = "auth_failed",
) -> None:
    """Atomically increment consecutive failed attempt counter, enforce lockout threshold, and log failure."""
    ip = get_client_ip(request)
    eff_ident = f"{scope}:{user.id}" if user is not None else str(identifier or scope)
    max_failures = max(1, int(getattr(settings, "LOGIN_MAX_FAILURES", 10) or 10))

    def _rec():
        if user is not None:
            if connection.vendor == "sqlite":
                User.objects.filter(id=user.id).update(is_active=user.is_active)
            locked_user = User.objects.select_for_update().filter(id=user.id).first()
            if locked_user is not None:
                locked_user.failed_login_attempts += 1
                if locked_user.failed_login_attempts >= max_failures:
                    lock_sec = getattr(settings, "LOGIN_LOCKOUT_SECONDS", 300)
                    locked_user.locked_until = timezone.now() + timedelta(seconds=lock_sec)
                locked_user.save(update_fields=["failed_login_attempts", "locked_until"])
        LoginAttempt.objects.create(identifier=eff_ident, ip_address=ip, succeeded=False)

    run_atomic_with_retry(_rec)
    record_audit(action=audit_action, request=request, actor=user, actor_identifier=eff_ident, success=False)


def _clear_auth_failures(user: User, *, scope: str | None = None, request=None) -> None:
    def _clr():
        User.objects.filter(id=user.id).filter(Q(failed_login_attempts__gt=0) | Q(locked_until__isnull=False)).update(
            failed_login_attempts=0,
            locked_until=None,
        )
        if scope:
            ip = get_client_ip(request) if request is not None else None
            LoginAttempt.objects.create(identifier=f"{scope}:{user.id}", ip_address=ip, succeeded=True)

    run_atomic_with_retry(_clr)
    user.failed_login_attempts = 0
    user.locked_until = None


def _verify_and_consume_totp(
    user: User,
    secret: str,
    totp_code: str,
    *,
    allow_new_secret: bool = False,
) -> tuple[bool, str | None, int | None]:
    """Verify TOTP within +-1 step window using constant-time compare and atomic step replay prevention."""
    code = str(totp_code or "").strip()
    if not secret or len(code) != 6 or not code.isdigit():
        return False, None, None

    totp_obj = pyotp.TOTP(secret)
    base_step = int(timezone.now().timestamp() // 30)
    matched_step: int | None = None
    for offset in (0, -1, 1):
        cand_step = base_step + offset
        if secrets.compare_digest(code, totp_obj.at(cand_step * 30)):
            matched_step = cand_step
            break

    if matched_step is None:
        return False, None, None

    def _consume() -> tuple[bool, str | None]:
        if not allow_new_secret:
            # Single atomic compare-and-set avoids SQLite read->write lock upgrades while serializing concurrent threads
            updated = (
                User.objects.filter(id=user.id)
                .filter(Q(last_totp_step__isnull=True) | Q(last_totp_step__lt=matched_step))
                .update(last_totp_step=matched_step)
            )
            if updated > 0:
                return True, "totp"
            if User.objects.filter(id=user.id).exists():
                return False, "totp_replay"
            return False, None

        if connection.vendor == "sqlite":
            User.objects.filter(id=user.id).update(is_active=user.is_active)
        locked_user = User.objects.select_for_update().filter(id=user.id).first()
        if locked_user is None:
            return False, None
        # Enrollment / rotation to a new secret: prevent concurrent replay if this new secret is already committed
        if locked_user.mfa_enabled and locked_user.mfa_secret_enc:
            try:
                cur_sec = decrypt_text(locked_user.mfa_secret_enc, f"mfa:{locked_user.id}")
                if cur_sec == secret and locked_user.last_totp_step is not None and matched_step <= locked_user.last_totp_step:
                    return False, "totp_replay"
            except Exception:
                pass
        User.objects.filter(id=user.id).update(last_totp_step=matched_step)
        return True, "totp"

    ok, reason = run_atomic_with_retry(_consume)
    if ok:
        user.last_totp_step = matched_step
        return True, reason, matched_step
    return False, reason, None


def _verify_totp_or_backup(user: User, totp_code: str = "", backup_code: str = "") -> tuple[bool, str | None]:
    """Verify a non-replayed TOTP code or single-use recovery code atomically for a user."""
    totp = str(totp_code or "").strip()
    backup = str(backup_code or "").strip().upper()
    if totp and user.mfa_secret_enc:
        try:
            secret = decrypt_text(user.mfa_secret_enc, f"mfa:{user.id}")
            ok, reason, _ = _verify_and_consume_totp(user, secret, totp, allow_new_secret=False)
            if ok:
                return True, "totp"
            if reason == "totp_replay":
                return False, "totp_replay"
        except Exception:
            pass
    if backup:
        def _consume_backup() -> bool:
            for bc in TOTPBackupCode.objects.select_for_update().filter(user=user, used_at__isnull=True):
                if check_password(backup, bc.code_hash):
                    bc.used_at = timezone.now()
                    bc.save(update_fields=["used_at"])
                    return True
            return False

        if run_atomic_with_retry(_consume_backup):
            return True, "backup_code"
    return False, None


def _sync_session_and_revoke_others(
    request,
    user: User,
    *,
    mfa_verified: bool | None = None,
    explicit_reauth: bool = False,
    revoke_others: bool = False,
) -> int:
    """Rotate session key, persist security flags & UserSession row, and optionally revoke other sessions."""
    prev_mfa_verified = bool(request.session.get("mfa_verified", False))
    prev_mfa_verified_at = request.session.get("mfa_verified_at")
    prev_pending_mfa = request.session.get("pending_mfa_secret_enc")

    backend = getattr(user, "backend", None) or "django.contrib.auth.backends.ModelBackend"

    def _sync_sess() -> int:
        login(request, user, backend=backend)

        now_ts = timezone.now().timestamp()
        if explicit_reauth:
            request.session["explicit_reauth_at"] = now_ts
        else:
            request.session.pop("explicit_reauth_at", None)

        if mfa_verified is not None:
            request.session["mfa_verified"] = bool(mfa_verified)
            if mfa_verified:
                request.session["mfa_verified_at"] = now_ts
            else:
                request.session.pop("mfa_verified_at", None)
        else:
            request.session["mfa_verified"] = prev_mfa_verified
            if prev_mfa_verified_at:
                request.session["mfa_verified_at"] = prev_mfa_verified_at

        if prev_pending_mfa:
            request.session["pending_mfa_secret_enc"] = prev_pending_mfa

        request.session.save()

        new_skey = getattr(request.session, "session_key", None)
        if new_skey:
            UserSession.objects.update_or_create(
                session_key=new_skey,
                defaults={
                    "user": user,
                    "ip_address": get_client_ip(request),
                    "user_agent": str(request.META.get("HTTP_USER_AGENT", ""))[:250],
                    "is_revoked": False,
                },
            )
        if revoke_others:
            return UserSession.objects.filter(user=user, is_revoked=False).exclude(session_key=new_skey or "").update(is_revoked=True)
        return 0

    return run_atomic_with_retry(_sync_sess)


def _verify_explicit_reauth(request) -> tuple[bool, Response | None]:
    """Require recent explicit re-auth or inline password (+ TOTP/backup code if MFA enabled) with throttling/lockout."""
    if has_recent_reauth(request, max_age_seconds=300):
        return True, None
    throttled = _check_auth_throttle(request, scope="reauth", user=request.user)
    if throttled is not None:
        return False, throttled
    pw = str(request.data.get("current_password") or request.data.get("password") or "")
    totp_code = str(request.data.get("totp_code", "")).strip()
    backup_code = str(request.data.get("backup_code", "")).strip()
    if not pw:
        return False, Response(
            {
                "detail": "Explicit re-authentication with your password and MFA verification code is required.",
                "reauth_required": True,
            },
            status=status.HTTP_403_FORBIDDEN,
        )
    if not request.user.check_password(pw):
        _record_credential_failure(request, scope="reauth", user=request.user, audit_action="reauth_failed")
        return False, Response(
            {"detail": "Current password is incorrect.", "reauth_required": True},
            status=status.HTTP_401_UNAUTHORIZED,
        )
    if request.user.mfa_enabled:
        mfa_ok, reason = _verify_totp_or_backup(request.user, totp_code, backup_code)
        if not mfa_ok:
            _record_credential_failure(
                request,
                scope="reauth",
                user=request.user,
                audit_action="reauth_mfa_replay" if reason == "totp_replay" else "reauth_mfa_failed",
            )
            detail = (
                "This TOTP code has already been used. Wait for the next 30-second code."
                if reason == "totp_replay"
                else "Valid MFA verification code or recovery code is required."
            )
            return False, Response(
                {"detail": detail, "reauth_required": True},
                status=status.HTTP_401_UNAUTHORIZED,
            )
    _clear_auth_failures(request.user, scope="reauth", request=request)
    record_audit(action="reauth_succeeded", request=request, actor=request.user)
    return True, None


def _generate_backup_codes_for_user(user: User) -> list[str]:
    """Generate 8 single-use recovery codes stored strictly as Argon2 hashes (never plaintext)."""
    with transaction.atomic():
        TOTPBackupCode.objects.filter(user=user, used_at__isnull=True).delete()
        plain_codes = [f"{secrets.token_hex(2).upper()}-{secrets.token_hex(2).upper()}" for _ in range(8)]
        for c in plain_codes:
            TOTPBackupCode.objects.create(user=user, code_hash=make_password(c))
    return plain_codes


def _original_deleted_username(u: User) -> str:
    raw = str(getattr(u, "username", "") or "")
    if raw.startswith("__del_") and "__" in raw[6:]:
        return raw.split("__", 2)[2]
    return raw


def _tombstone_deleted_username(u: User) -> str:
    orig = _original_deleted_username(u)
    if orig and not u.registration_number:
        u.registration_number = orig[:64]
    prefix = f"__del_{str(u.id).replace('-', '')[:10]}__"
    if not str(u.username or "").startswith(prefix):
        u.username = f"{prefix}{orig}"[:150]
    return u.username


def _serialize_user(
    u: User,
    master_rec: StudentMasterRecord | None = None,
    *,
    include_security_meta: bool = False,
) -> dict:
    fp_data = None
    if u.role == UserRole.FACULTY:
        try:
            fp = u.faculty_permissions
            fp_data = {
                "can_view_requests": fp.can_view_requests,
                "can_approve": fp.can_approve,
                "can_reject": fp.can_reject,
                "can_request_info": fp.can_request_info,
                "can_edit_student_info": fp.can_edit_student_info,
                "can_generate_certificates": fp.can_generate_certificates,
                "can_manage_templates": fp.can_manage_templates,
                "can_manage_questions": fp.can_manage_questions,
                "can_export_records": fp.can_export_records,
                "allowed_certificate_type_ids": fp.allowed_certificate_type_ids,
                "allowed_event_ids": fp.allowed_event_ids,
                "allowed_departments": fp.allowed_departments,
                "allowed_batches": fp.allowed_batches,
                "allowed_view_field_keys": fp.allowed_view_field_keys,
                "max_batch_size": fp.max_batch_size,
                "can_request_batch_verification": fp.can_request_batch_verification,
            }
        except FacultyPermission.DoesNotExist:
            fp_data = {}
    elif u.role == UserRole.ADMIN:
        fp_data = {
            "can_view_requests": True,
            "can_approve": True,
            "can_reject": True,
            "can_request_info": True,
            "can_edit_student_info": True,
            "can_generate_certificates": True,
            "can_manage_templates": True,
            "can_manage_questions": True,
            "can_export_records": True,
            "allowed_certificate_type_ids": [],
            "allowed_event_ids": [],
            "allowed_departments": [],
            "allowed_batches": [],
            "allowed_view_field_keys": [],
            "max_batch_size": 5000,
            "can_request_batch_verification": True,
        }

    mrec = master_rec
    if u.role == UserRole.STUDENT and mrec is None and u.registration_number:
        mrec = StudentMasterRecord.objects.filter(registration_number__iexact=u.registration_number).first()

    eff_name = mrec.full_name if (u.role == UserRole.STUDENT and mrec) else (u.full_name or u.get_full_name() or u.username)
    eff_dept = mrec.department if (u.role == UserRole.STUDENT and mrec) else u.department
    eff_email = (mrec.email or u.email) if (u.role == UserRole.STUDENT and mrec) else u.email

    eff_username = _original_deleted_username(u) if u.is_deleted else u.username
    data = {
        "id": str(u.id),
        "username": eff_username,
        "role": u.role,
        "registration_number": mrec.registration_number if (u.role == UserRole.STUDENT and mrec) else (u.registration_number or eff_username),
        "full_name": eff_name,
        "department": eff_dept,
        "email": eff_email,
        "batch_label": mrec.batch_label if mrec else "",
        "graduation_year": mrec.graduation_year if mrec else None,
        "master_data_sourced": bool(mrec) if u.role == UserRole.STUDENT else True,
        "master_record_archived": bool(mrec.is_archived) if mrec else False,
        "mobile_number": u.mobile_number,
        "is_active": u.is_active,
        "is_suspended": u.is_suspended,
        "is_locked": u.is_locked_out(),
        "is_deleted": u.is_deleted,
        "deleted_at": u.deleted_at.isoformat() if u.deleted_at else None,
        "mfa_enabled": bool(u.mfa_enabled and u.role == UserRole.ADMIN),
        "mfa_mandatory": u.role == UserRole.ADMIN,
        "mfa_enrollment_required": bool(u.role == UserRole.ADMIN and not u.mfa_enabled),
        "must_change_password": u.must_change_password,
        "faculty_permissions": fp_data,
    }
    if include_security_meta:
        data["mfa_backup_codes_remaining"] = (
            TOTPBackupCode.objects.filter(user=u, used_at__isnull=True).count()
            if u.role == UserRole.ADMIN
            else 0
        )
    return data


class CsrfInitView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        return Response({"csrfToken": get_token(request)})


def _resolve_login_candidates(identifier: str, effective_portal: str | None = None) -> list[User]:
    """Return active (non-deleted) password login candidates prioritized cleanly without tombstone shadowing."""
    candidates = list(
        User.objects.filter(is_deleted=False)
        .filter(
            Q(username__iexact=identifier)
            | Q(registration_number__iexact=identifier)
            | Q(email__iexact=identifier)
        )
        .order_by("-date_joined")
    )
    if not candidates:
        return []
    ident_cf = identifier.casefold()

    def _priority(u: User) -> tuple[int, int, int, int, int]:
        non_student = 0 if u.role != UserRole.STUDENT else 1
        active_auth = 0 if u.can_authenticate_portal() else 1
        portal_match = 0 if (effective_portal and u.role == effective_portal) else 1
        exact_username = 0 if (u.username or "").strip().casefold() == ident_cf else 1
        exact_reg = 0 if (u.registration_number or "").strip().casefold() == ident_cf else 1
        return (non_student, active_auth, portal_match, exact_username, exact_reg)

    candidates.sort(key=_priority)
    return candidates


def _resolve_login_candidate(identifier: str, effective_portal: str | None = None) -> User | None:
    """Resolve top priority active (non-deleted) user candidate for password login."""
    candidates = _resolve_login_candidates(identifier, effective_portal)
    return candidates[0] if candidates else None


class LoginView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        identifier = str(request.data.get("identifier", "")).strip()
        password = str(request.data.get("password", ""))
        totp_code = str(request.data.get("totp_code", "")).strip()
        portal_hint = str(request.data.get("portal", "")).strip().upper()
        ip = get_client_ip(request)

        if not identifier or not password:
            return Response({"detail": "Invalid credentials."}, status=status.HTTP_400_BAD_REQUEST)

        host_portal = resolve_portal_from_request(request)
        effective_portal = host_portal or (
            portal_hint if portal_hint in (UserRole.STUDENT, UserRole.FACULTY, UserRole.ADMIN) else None
        )
        candidates = _resolve_login_candidates(identifier, effective_portal)
        user_obj = candidates[0] if candidates else None

        throttled = _check_auth_throttle(request, scope="login", user=user_obj, identifier=identifier)
        if throttled is not None:
            return throttled

        auth_user = None
        for cand in candidates:
            if not cand.can_authenticate_portal():
                continue
            if cand.id != getattr(user_obj, "id", None):
                cand_throttled = _check_auth_throttle(request, scope="login", user=cand, identifier=identifier)
                if cand_throttled is not None:
                    continue
            checked = authenticate(request, username=cand.username, password=password)
            if checked is not None and checked.can_authenticate_portal():
                auth_user = checked
                if not effective_portal or checked.role == effective_portal:
                    break

        if auth_user is None or not auth_user.can_authenticate_portal():
            _record_credential_failure(
                request,
                scope="login",
                user=user_obj,
                identifier=identifier,
                audit_action="login_failed",
            )
            # Uniform response prevents credential enumeration
            return Response({"detail": "Invalid credentials."}, status=status.HTTP_401_UNAUTHORIZED)

        if effective_portal and auth_user.role != effective_portal:
            record_audit(
                action="login_role_mismatch",
                request=request,
                actor=auth_user,
                success=False,
                details={"expected_portal": effective_portal, "actual_role": auth_user.role},
            )
            return Response({"detail": "Invalid credentials for this portal."}, status=status.HTTP_403_FORBIDDEN)

        if auth_user.role == UserRole.STUDENT:
            return Response(
                {"detail": "Students sign in using Register Number and Full Name on the Student Portal."},
                status=status.HTTP_403_FORBIDDEN,
            )

        # MFA check applies ONLY to Administrators (Faculty authenticates cleanly with ID + Password only)
        mfa_session_verified = False
        if auth_user.role == UserRole.ADMIN and auth_user.mfa_enabled:
            backup_code = str(request.data.get("backup_code", "")).strip()
            if not totp_code and not backup_code:
                return Response({"mfa_required": True, "detail": "Verification code required."}, status=status.HTTP_200_OK)
            mfa_ok, reason = _verify_totp_or_backup(auth_user, totp_code, backup_code)
            if not mfa_ok:
                _record_credential_failure(
                    request,
                    scope="login",
                    user=auth_user,
                    identifier=identifier,
                    audit_action="login_mfa_replay" if reason == "totp_replay" else "login_mfa_failed",
                )
                detail = (
                    "This TOTP code has already been used. Wait for the next 30-second code."
                    if reason == "totp_replay"
                    else "Invalid verification code."
                )
                return Response({"detail": detail}, status=status.HTTP_401_UNAUTHORIZED)
            mfa_session_verified = True

        _clear_auth_failures(auth_user, scope="login", request=request)

        # Django login() performs session key rotation (cycle_key) against session fixation
        _sync_session_and_revoke_others(
            request,
            auth_user,
            mfa_verified=mfa_session_verified,
            explicit_reauth=False,
            revoke_others=False,
        )
        run_atomic_with_retry(lambda: LoginAttempt.objects.create(identifier=identifier, ip_address=ip, succeeded=True))
        if auth_user.role == UserRole.ADMIN and not auth_user.mfa_enabled:
            record_audit(action="login_mfa_enrollment_required", request=request, actor=auth_user, success=True)
            return Response({
                "user": _serialize_user(auth_user, include_security_meta=True),
                "mfa_enrollment_required": True,
            })
        record_audit(action="login_succeeded", request=request, actor=auth_user, success=True)
        return Response({"user": _serialize_user(auth_user, include_security_meta=True)})


class LogoutView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        skey = getattr(request.session, "session_key", None)
        if skey:
            UserSession.objects.filter(session_key=skey).update(is_revoked=True)
        record_audit(action="logout", request=request, actor=request.user, success=True)
        logout(request)
        return Response({"detail": "Logged out."})


class MeView(APIView):
    permission_classes = [IsActivePortalUser]
    allow_pending_password_change = True
    allow_pending_mfa_onboarding = True

    def get(self, request):
        unread = Notification.objects.filter(recipient=request.user, is_read=False).count()
        mfa_session_verified = True
        if request.user.role == UserRole.ADMIN:
            mfa_session_verified = bool(request.user.mfa_enabled and request.session.get("mfa_verified", False))
        return Response({
            "user": _serialize_user(request.user, include_security_meta=True),
            "unread_notifications": unread,
            "mfa_session_verified": mfa_session_verified,
        })


class ChangePasswordView(APIView):
    permission_classes = [IsActivePortalUser]
    allow_pending_password_change = True
    allow_pending_mfa_onboarding = True

    def post(self, request):
        throttled = _check_auth_throttle(request, scope="change_pw", user=request.user)
        if throttled is not None:
            return throttled
        current_pw = str(request.data.get("current_password", ""))
        new_pw = str(request.data.get("new_password", ""))
        if not request.user.check_password(current_pw):
            _record_credential_failure(
                request,
                scope="change_pw",
                user=request.user,
                audit_action="password_change_failed",
            )
            return Response({"detail": "Current password is incorrect."}, status=status.HTTP_400_BAD_REQUEST)
        if current_pw == new_pw or request.user.check_password(new_pw):
            return Response({"detail": "New password must be different from your current password."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            validate_password(new_pw, request.user)
        except DjangoValidationError as exc:
            return Response({"detail": " ".join(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)
        request.user.set_password(new_pw)
        request.user.must_change_password = False
        request.user.save(update_fields=["password", "must_change_password"])
        _clear_auth_failures(request.user, scope="change_pw", request=request)
        revoked = _sync_session_and_revoke_others(request, request.user, explicit_reauth=False, revoke_others=True)
        record_audit(
            action="password_changed",
            request=request,
            actor=request.user,
            details={"revoked_other_sessions": revoked},
        )
        return Response({
            "detail": "Password updated successfully. All other active sessions have been signed out.",
            "user": _serialize_user(request.user, include_security_meta=True),
            "revoked_other_sessions": revoked,
        })


class ForgotPasswordRequestView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        identifier = str(request.data.get("identifier", "")).strip()
        if not identifier:
            return Response({"detail": "Faculty ID or email address is required."}, status=status.HTTP_400_BAD_REQUEST)
        ip = get_client_ip(request)
        recent = LoginAttempt.objects.filter(
            identifier=f"reset:{ip}", created_at__gte=timezone.now() - timedelta(minutes=10)
        ).count()
        if recent >= 10:
            return Response(
                {"detail": "If an eligible account exists, your password reset request has been submitted for administrator review."},
                status=status.HTTP_200_OK,
            )
        LoginAttempt.objects.create(identifier=f"reset:{ip}", ip_address=ip, succeeded=True)

        user_obj = (
            User.objects.filter(is_deleted=False)
            .filter(Q(username__iexact=identifier) | Q(email__iexact=identifier) | Q(registration_number__iexact=identifier))
            .order_by("-date_joined")
            .first()
        )
        if user_obj and user_obj.can_authenticate_portal():
            PasswordResetRequest.objects.create(
                user=user_obj,
                requested_identifier=identifier,
                status=PasswordResetRequestStatus.PENDING,
                ip_address=ip,
            )
            record_audit(action="password_reset_requested", request=request, actor=user_obj)
        else:
            record_audit(
                action="password_reset_requested_unknown",
                request=request,
                actor_identifier=identifier,
                success=False,
            )
        return Response(
            {"detail": "If an eligible account exists, your password reset request has been submitted for administrator review."},
            status=status.HTTP_200_OK,
        )


class PasswordResetConfirmView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        ip = get_client_ip(request)
        recent_fails = LoginAttempt.objects.filter(
            ip_address=ip, succeeded=False, created_at__gte=timezone.now() - timedelta(minutes=15)
        ).count()
        if recent_fails >= 15:
            return Response({"detail": "Too many attempts. Please try again later."}, status=status.HTTP_429_TOO_MANY_REQUESTS)

        raw_token = str(request.data.get("token", "")).strip()
        new_pw = str(request.data.get("new_password", ""))
        if not raw_token or not new_pw:
            return Response({"detail": "Token and new password are required."}, status=status.HTTP_400_BAD_REQUEST)
        token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        with transaction.atomic():
            tok = PasswordResetToken.objects.select_for_update().select_related("user").filter(token_hash=token_hash).first()
            if not tok or not tok.is_valid() or not tok.user.can_authenticate_portal():
                LoginAttempt.objects.create(identifier="password_reset", ip_address=ip, succeeded=False)
                return Response({"detail": "Invalid or expired reset token."}, status=status.HTTP_400_BAD_REQUEST)
            try:
                validate_password(new_pw, tok.user)
            except DjangoValidationError as exc:
                return Response({"detail": " ".join(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)

            tok.user.set_password(new_pw)
            tok.user.must_change_password = False
            tok.user.failed_login_attempts = 0
            tok.user.locked_until = None
            tok.user.save()
            tok.used_at = timezone.now()
            tok.save(update_fields=["used_at"])

            # Invalidate all existing sessions and mark approved reset requests completed (preserve MFA!)
            UserSession.objects.filter(user=tok.user, is_revoked=False).update(is_revoked=True)
            PasswordResetRequest.objects.filter(
                user=tok.user, status=PasswordResetRequestStatus.APPROVED
            ).update(status=PasswordResetRequestStatus.COMPLETED)
            Notification.objects.create(
                recipient=tok.user,
                title="Password Changed",
                message="Your portal password was recently reset. All previous sessions have been signed out.",
            )
            record_audit(action="password_reset_completed", request=request, actor=tok.user)
        return Response({"detail": "Password has been reset. You may now sign in."})


class MfaSetupView(APIView):
    permission_classes = [IsActivePortalUser]
    allow_pending_password_change = True
    allow_pending_mfa_onboarding = True

    def post(self, request):
        if request.user.role != UserRole.ADMIN:
            return Response({"detail": "TOTP MFA is enabled for Administrator accounts only."}, status=status.HTTP_403_FORBIDDEN)
        if request.user.mfa_enabled:
            ok, err_resp = _verify_explicit_reauth(request)
            if not ok:
                return err_resp
        secret = pyotp.random_base32()
        # Stage candidate secret in session so rotating MFA never overwrites active secret before verification
        request.session["pending_mfa_secret_enc"] = encrypt_text(secret, f"mfa-pending:{request.user.id}")
        if not request.user.mfa_enabled:
            request.user.mfa_secret_enc = encrypt_text(secret, f"mfa:{request.user.id}")
            request.user.save(update_fields=["mfa_secret_enc"])
        uri = pyotp.TOTP(secret).provisioning_uri(
            name=request.user.email or request.user.username,
            issuer_name="CMS (Certificate Management System)",
        )
        record_audit(
            action="mfa_rotation_initiated" if request.user.mfa_enabled else "mfa_setup_initiated",
            request=request,
            actor=request.user,
        )
        return Response({"provisioning_uri": uri, "secret": secret, "rotating": bool(request.user.mfa_enabled)})


class MfaEnableView(APIView):
    permission_classes = [IsActivePortalUser]
    allow_pending_password_change = True
    allow_pending_mfa_onboarding = True

    def post(self, request):
        if request.user.role != UserRole.ADMIN:
            return Response({"detail": "TOTP MFA is enabled for Administrator accounts only."}, status=status.HTTP_403_FORBIDDEN)
        throttled = _check_auth_throttle(request, scope="mfa_enable", user=request.user)
        if throttled is not None:
            return throttled
        code = str(request.data.get("code", "")).strip()
        secret = None
        pending_enc = request.session.get("pending_mfa_secret_enc")
        if pending_enc:
            try:
                secret = decrypt_text(pending_enc, f"mfa-pending:{request.user.id}")
            except Exception:
                secret = None
        elif not request.user.mfa_enabled and request.user.mfa_secret_enc:
            secret = decrypt_text(request.user.mfa_secret_enc, f"mfa:{request.user.id}")

        if not secret:
            return Response({"detail": "Initialize MFA setup first."}, status=status.HTTP_400_BAD_REQUEST)
        if len(code) != 6 or not code.isdigit():
            _record_credential_failure(request, scope="mfa_enable", user=request.user, audit_action="mfa_enable_failed")
            return Response({"detail": "Invalid verification code."}, status=status.HTTP_400_BAD_REQUEST)

        totp_obj = pyotp.TOTP(secret)
        base_step = int(timezone.now().timestamp() // 30)
        matched_step: int | None = None
        for offset in (0, -1, 1):
            cand_step = base_step + offset
            if secrets.compare_digest(code, totp_obj.at(cand_step * 30)):
                matched_step = cand_step
                break
        if matched_step is None:
            _record_credential_failure(request, scope="mfa_enable", user=request.user, audit_action="mfa_enable_failed")
            return Response({"detail": "Invalid verification code."}, status=status.HTTP_400_BAD_REQUEST)

        was_enabled = bool(request.user.mfa_enabled)
        initial_codes: list[str] = []

        def _enroll():
            if connection.vendor == "sqlite":
                User.objects.filter(id=request.user.id).update(is_active=request.user.is_active)
            locked_user = User.objects.select_for_update().filter(id=request.user.id).first()
            if locked_user is None:
                return False, "not_found", False, []
            was = bool(locked_user.mfa_enabled)
            if was and locked_user.mfa_secret_enc:
                try:
                    cur_sec = decrypt_text(locked_user.mfa_secret_enc, f"mfa:{locked_user.id}")
                    if cur_sec == secret and locked_user.last_totp_step is not None and matched_step <= locked_user.last_totp_step:
                        return False, "totp_replay", was, []
                except Exception:
                    pass
            locked_user.mfa_secret_enc = encrypt_text(secret, f"mfa:{locked_user.id}")
            locked_user.mfa_enabled = True
            locked_user.last_totp_step = matched_step
            locked_user.failed_login_attempts = 0
            locked_user.locked_until = None
            locked_user.save(
                update_fields=[
                    "mfa_secret_enc",
                    "mfa_enabled",
                    "last_totp_step",
                    "failed_login_attempts",
                    "locked_until",
                ]
            )
            codes: list[str] = []
            if not TOTPBackupCode.objects.filter(user=locked_user, used_at__isnull=True).exists():
                codes = _generate_backup_codes_for_user(locked_user)
            return True, None, was, codes

        enrolled_ok, fail_reason, was_enabled, initial_codes = run_atomic_with_retry(_enroll)
        if not enrolled_ok:
            _record_credential_failure(
                request,
                scope="mfa_enable",
                user=request.user,
                audit_action="mfa_enable_replay" if fail_reason == "totp_replay" else "mfa_enable_failed",
            )
            detail = (
                "This TOTP code has already been used. Wait for the next 30-second code."
                if fail_reason == "totp_replay"
                else "Invalid verification code."
            )
            return Response({"detail": detail}, status=status.HTTP_400_BAD_REQUEST)

        request.user.refresh_from_db()
        _clear_auth_failures(request.user, scope="mfa_enable", request=request)

        request.session.pop("pending_mfa_secret_enc", None)
        revoked = _sync_session_and_revoke_others(
            request,
            request.user,
            mfa_verified=True,
            explicit_reauth=False,
            revoke_others=True,
        )
        request.session.pop("explicit_reauth_at", None)
        record_audit(
            action="mfa_rotated" if was_enabled else "mfa_enabled",
            request=request,
            actor=request.user,
            details={"revoked_other_sessions": revoked},
        )
        payload = {
            "detail": "MFA authenticator rotated successfully." if was_enabled else "MFA enabled.",
            "user": _serialize_user(request.user, include_security_meta=True),
            "revoked_other_sessions": revoked,
        }
        if initial_codes:
            payload["backup_codes"] = initial_codes
        return Response(payload)


class MfaDisableView(APIView):
    """Disable optional MFA for Faculty; strictly blocked for all Administrator accounts."""

    permission_classes = [IsActivePortalUser]

    def post(self, request):
        if request.user.role == UserRole.ADMIN:
            record_audit(action="admin_mfa_disable_blocked", request=request, actor=request.user, success=False)
            return Response(
                {
                    "detail": "Mandatory TOTP MFA cannot be disabled for Administrator accounts. Use authenticator secret rotation instead.",
                    "code": "mfa_mandatory",
                },
                status=status.HTTP_403_FORBIDDEN,
            )
        if request.user.role != UserRole.FACULTY:
            return Response({"detail": "Not permitted."}, status=status.HTTP_403_FORBIDDEN)
        if not request.user.mfa_enabled:
            return Response({"detail": "MFA is not currently enabled."}, status=status.HTTP_400_BAD_REQUEST)
        ok, err_resp = _verify_explicit_reauth(request)
        if not ok:
            return err_resp

        with transaction.atomic():
            request.user.mfa_enabled = False
            request.user.mfa_secret_enc = ""
            request.user.save(update_fields=["mfa_enabled", "mfa_secret_enc"])
            TOTPBackupCode.objects.filter(user=request.user, used_at__isnull=True).delete()

        request.session.pop("pending_mfa_secret_enc", None)
        revoked = _sync_session_and_revoke_others(request, request.user, mfa_verified=False, revoke_others=True)
        request.session.pop("explicit_reauth_at", None)
        record_audit(
            action="mfa_disabled",
            request=request,
            actor=request.user,
            details={"revoked_other_sessions": revoked},
        )
        return Response({
            "detail": "Optional MFA disabled.",
            "user": _serialize_user(request.user, include_security_meta=True),
            "revoked_other_sessions": revoked,
        })


class AdminUserListCreateView(APIView):
    permission_classes = [IsAdminRole]

    def get(self, request):
        role_filter = request.query_params.get("role", "").strip().upper()
        q = request.query_params.get("q", "").strip()
        include_deleted = request.query_params.get("include_deleted", "").lower() == "true"
        qs = User.objects.select_related("faculty_permissions").all().order_by("role", "registration_number", "username")
        if not include_deleted:
            qs = qs.filter(is_deleted=False)
        if role_filter in (UserRole.STUDENT, UserRole.FACULTY, UserRole.ADMIN):
            qs = qs.filter(role=role_filter)
        else:
            # Exclude Master-Data student shadow accounts from Admin Users Management by default
            qs = qs.filter(role__in=[UserRole.FACULTY, UserRole.ADMIN])
        if q:
            qs = qs.filter(
                Q(username__icontains=q)
                | Q(registration_number__icontains=q)
                | Q(full_name__icontains=q)
                | Q(department__icontains=q)
                | Q(email__icontains=q)
            )
        page = parse_positive_int(request.query_params.get("page"), 1, min_val=1, max_val=10000)
        page_size = parse_positive_int(request.query_params.get("page_size"), 50, min_val=1, max_val=200)
        total = qs.count()
        offset = (page - 1) * page_size
        users_page = list(qs[offset:offset + page_size])
        regs = [u.registration_number for u in users_page if u.role == UserRole.STUDENT and u.registration_number]
        m_map = {
            r.registration_number.casefold(): r
            for r in StudentMasterRecord.objects.filter(registration_number__in=regs)
        } if regs else {}
        return Response({
            "results": [
                _serialize_user(u, master_rec=m_map.get((u.registration_number or "").casefold()))
                for u in users_page
            ],
            "total": total,
            "page": page,
            "page_size": page_size,
        })

    def post(self, request):
        username = str(request.data.get("username", "")).strip()
        reg_no = str(request.data.get("registration_number", "")).strip()
        role = str(request.data.get("role", UserRole.STUDENT)).strip().upper()
        full_name = str(request.data.get("full_name", "")).strip()
        department = str(request.data.get("department", "")).strip()
        email = str(request.data.get("email", "")).strip()
        password = str(request.data.get("password", ""))

        if role not in (UserRole.STUDENT, UserRole.FACULTY, UserRole.ADMIN):
            return Response({"detail": "Invalid role."}, status=status.HTTP_400_BAD_REQUEST)
        if not username:
            username = reg_no
        if not username:
            return Response({"detail": "Username or registration number is required."}, status=status.HTTP_400_BAD_REQUEST)
        if role == UserRole.STUDENT:
            lookup_reg = reg_no or username
            mrec = StudentMasterRecord.objects.filter(registration_number__iexact=lookup_reg, is_archived=False).first()
            if not mrec:
                return Response(
                    {"detail": "Student accounts must match an active record in Master Data. Import the student in Master Data first."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            reg_no = mrec.registration_number
            username = mrec.registration_number
            full_name = mrec.full_name
            department = mrec.department
            email = mrec.email
        fac_perms_raw = request.data.get("faculty_permissions")
        parsed_fac_perms: dict[str, bool] = {}
        if role == UserRole.FACULTY and fac_perms_raw is not None:
            if not isinstance(fac_perms_raw, dict):
                return Response({"detail": "faculty_permissions must be a JSON object."}, status=status.HTTP_400_BAD_REQUEST)
            allowed_bool_perms = (
                "can_view_requests",
                "can_approve",
                "can_reject",
                "can_request_info",
                "can_edit_student_info",
                "can_generate_certificates",
                "can_manage_templates",
                "can_manage_questions",
                "can_export_records",
                "can_request_batch_verification",
            )
            for p_field in allowed_bool_perms:
                if p_field in fac_perms_raw:
                    try:
                        parsed_fac_perms[p_field] = parse_strict_bool(fac_perms_raw[p_field], p_field)
                    except ValueError as exc:
                        return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        # Require explicit password or generate strong random one-time password (never use reg_no as password!)
        generated_pw = None
        if not password:
            generated_pw = secrets.token_urlsafe(10) + "A1!"
            password = generated_pw
        try:
            validate_password(password)
        except DjangoValidationError as exc:
            return Response({"detail": " ".join(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)

        def _create_user_atomic():
            if connection.vendor == "sqlite":
                User.objects.filter(id=request.user.id).update(is_active=True)
            if User.objects.select_for_update().filter(username__iexact=username, is_deleted=False).exists():
                return None, Response({"detail": "User with that identifier already exists."}, status=status.HTTP_409_CONFLICT)

            # Release any stale/soft-deleted tombstones holding this username so deleted IDs can be reused cleanly
            for stale_deleted in User.objects.select_for_update().filter(username__iexact=username, is_deleted=True):
                _tombstone_deleted_username(stale_deleted)
                stale_deleted.save(update_fields=["username", "registration_number"])

            try:
                # Inner savepoint prevents IntegrityError from poisoning outer atomic block on PostgreSQL
                with transaction.atomic():
                    new_user = User.objects.create_user(
                        username=username,
                        password=password,
                        email=email,
                        role=role,
                        registration_number=reg_no,
                        full_name=full_name,
                        department=department,
                        must_change_password=bool(generated_pw),
                    )
                    if role == UserRole.FACULTY:
                        FacultyPermission.objects.create(faculty=new_user, **parsed_fac_perms)
            except IntegrityError:
                return None, Response(
                    {"detail": "User with that identifier already exists."},
                    status=status.HTTP_409_CONFLICT,
                )
            return new_user, None

        user, err_resp = run_atomic_with_retry(_create_user_atomic)
        if err_resp is not None:
            return err_resp

        record_audit(
            action="user_created",
            request=request,
            target_type="User",
            target_id=str(user.id),
            details={"role": role, "username": username, "department": department},
        )
        resp = {"user": _serialize_user(user)}
        if generated_pw:
            resp["one_time_password"] = generated_pw
        return Response(resp, status=status.HTTP_201_CREATED)


class AdminUserDetailView(APIView):
    permission_classes = [IsAdminRole]

    def patch(self, request, user_id):
        # Privilege / status changes require recent explicit re-authentication
        if any(k in request.data for k in ("role", "is_active", "is_suspended", "unlock")) and not has_recent_reauth(request):
            return Response(
                {"detail": "Re-authentication required for privilege or account status changes.", "reauth_required": True},
                status=status.HTTP_403_FORBIDDEN,
            )

        if "role" in request.data and request.data["role"] not in (UserRole.STUDENT, UserRole.FACULTY, UserRole.ADMIN):
            return Response({"detail": "Invalid user role."}, status=status.HTTP_400_BAD_REQUEST)

        parsed_active: bool | None = None
        parsed_suspended: bool | None = None
        parsed_unlock: bool | None = None
        try:
            if "is_active" in request.data:
                parsed_active = parse_strict_bool(request.data["is_active"], "is_active")
            if "is_suspended" in request.data:
                parsed_suspended = parse_strict_bool(request.data["is_suspended"], "is_suspended")
            if "unlock" in request.data:
                parsed_unlock = parse_strict_bool(request.data["unlock"], "unlock")
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        def _do_patch():
            if connection.vendor == "sqlite":
                User.objects.filter(id=request.user.id).update(is_active=True)
            active_admin_ids = set(
                User.objects.select_for_update()
                .filter(role=UserRole.ADMIN, is_active=True, is_suspended=False, is_deleted=False)
                .values_list("id", flat=True)
            )
            user = User.objects.select_for_update().filter(id=user_id).first()
            if not user:
                return {"detail": "User not found."}, status.HTTP_404_NOT_FOUND, None

            eff_role = request.data.get("role") if "role" in request.data else user.role
            next_active = parsed_active if parsed_active is not None else user.is_active
            next_suspended = parsed_suspended if parsed_suspended is not None else user.is_suspended
            demoting = eff_role != UserRole.ADMIN
            disabling = (not next_active) or next_suspended
            if user.id == request.user.id and (disabling or demoting):
                return (
                    {"detail": "You cannot demote, deactivate, or suspend your own administrator account."},
                    status.HTTP_400_BAD_REQUEST,
                    None,
                )
            if user.role == UserRole.ADMIN and (disabling or demoting):
                if not any(aid != user.id for aid in active_admin_ids):
                    return (
                        {"detail": "Cannot demote, deactivate, or suspend the last active administrator."},
                        status.HTTP_400_BAD_REQUEST,
                        None,
                    )

            for field in ("full_name", "department", "email", "registration_number", "mobile_number"):
                if field in request.data:
                    if user.role == UserRole.STUDENT and field != "mobile_number":
                        return (
                            {"detail": "Student profile attributes come from Master Data only. Update the Master Workbook instead."},
                            status.HTTP_400_BAD_REQUEST,
                            None,
                        )
                    setattr(user, field, str(request.data[field]).strip())
            old_role = user.role
            if parsed_active is not None:
                user.is_active = parsed_active
            if parsed_suspended is not None:
                user.is_suspended = parsed_suspended
            if parsed_unlock or parsed_active is True or parsed_suspended is False:
                user.failed_login_attempts = 0
                user.locked_until = None
                req_ip = get_client_ip(request)
                for sc in ("login", "change_pw", "mfa_enable", "reauth"):
                    LoginAttempt.objects.create(identifier=f"{sc}:{user.id}", ip_address=req_ip, succeeded=True)
            if "role" in request.data and request.data["role"] in (UserRole.STUDENT, UserRole.FACULTY, UserRole.ADMIN):
                user.role = request.data["role"]
                if user.role == UserRole.FACULTY:
                    FacultyPermission.objects.get_or_create(faculty=user)
            user.save()
            if not user.is_active or user.is_suspended or user.role != old_role:
                UserSession.objects.filter(user=user, is_revoked=False).update(is_revoked=True)
            return (
                {"user": _serialize_user(user)},
                status.HTTP_200_OK,
                {
                    "action": "user_updated",
                    "target_type": "User",
                    "target_id": str(user.id),
                    "details": {"is_active": user.is_active, "is_suspended": user.is_suspended, "role": user.role},
                },
            )

        payload, code_status, audit_info = run_atomic_with_retry(_do_patch)
        if audit_info:
            record_audit(request=request, **audit_info)
        return Response(payload, status=code_status)

    def delete(self, request, user_id):
        from apps.certificates.models import CertificateRequest, IssuedCertificate

        permanent = request.query_params.get("permanent", "").lower() == "true"
        if permanent and not has_recent_reauth(request):
            return Response(
                {"detail": "Re-authentication required for permanent account deletion.", "reauth_required": True},
                status=status.HTTP_403_FORBIDDEN,
            )

        def _do_delete():
            if connection.vendor == "sqlite":
                User.objects.filter(id=request.user.id).update(is_active=True)
            active_admin_ids = set(
                User.objects.select_for_update()
                .filter(role=UserRole.ADMIN, is_active=True, is_suspended=False, is_deleted=False)
                .values_list("id", flat=True)
            )
            user = User.objects.select_for_update().filter(id=user_id).first()
            if not user:
                return {"detail": "User not found."}, status.HTTP_404_NOT_FOUND, None
            if user.id == request.user.id:
                return {"detail": "You cannot delete your own currently logged-in administrator account."}, status.HTTP_400_BAD_REQUEST, None
            if user.role == UserRole.ADMIN and not any(aid != user.id for aid in active_admin_ids):
                return {"detail": "Cannot delete the last active administrator account."}, status.HTTP_400_BAD_REQUEST, None

            has_history = (
                CertificateRequest.objects.filter(Q(student=user) | Q(reviewed_by=user)).exists()
                or IssuedCertificate.objects.filter(Q(student=user) | Q(issued_by=user)).exists()
            )

            if permanent:
                if has_history:
                    return (
                        {"detail": "Account has historical certificate requests or issued certificates. Use soft delete to preserve institutional records."},
                        status.HTTP_409_CONFLICT,
                        None,
                    )
                username = user.username
                role = user.role
                user.delete()
                return (
                    {"detail": "Account permanently deleted.", "deletion_type": "permanent"},
                    status.HTTP_200_OK,
                    {
                        "action": "user_permanently_deleted",
                        "target_type": "User",
                        "target_id": str(user_id),
                        "details": {"username": username, "role": role},
                    },
                )

            orig_username = _original_deleted_username(user)
            _tombstone_deleted_username(user)
            user.is_deleted = True
            user.is_active = False
            user.deleted_at = timezone.now()
            user.deleted_by = request.user
            user.save(update_fields=["username", "registration_number", "is_deleted", "is_active", "deleted_at", "deleted_by"])
            UserSession.objects.filter(user=user, is_revoked=False).update(is_revoked=True)
            return (
                {
                    "detail": "Account deactivated, sessions revoked, and login ID released for reuse (historical audit records preserved).",
                    "deletion_type": "soft",
                    "user": _serialize_user(user),
                },
                status.HTTP_200_OK,
                {
                    "action": "user_soft_deleted",
                    "target_type": "User",
                    "target_id": str(user.id),
                    "details": {"username": orig_username, "role": user.role, "has_history": has_history},
                },
            )

        payload, code_status, audit_info = run_atomic_with_retry(_do_delete)
        if audit_info:
            record_audit(request=request, **audit_info)
        return Response(payload, status=code_status)


class AdminFacultyPermissionsView(APIView):
    permission_classes = [IsAdminRole]

    def put(self, request, user_id):
        user = User.objects.filter(id=user_id, role=UserRole.FACULTY).first()
        if not user:
            return Response({"detail": "Faculty account not found."}, status=status.HTTP_404_NOT_FOUND)
        fp, _ = FacultyPermission.objects.get_or_create(faculty=user)
        bool_fields = (
            "can_view_requests",
            "can_approve",
            "can_reject",
            "can_request_info",
            "can_edit_student_info",
            "can_generate_certificates",
            "can_manage_templates",
            "can_manage_questions",
            "can_export_records",
            "can_request_batch_verification",
        )
        for bf in bool_fields:
            if bf in request.data:
                setattr(fp, bf, bool(request.data[bf]))
        for list_field in (
            "allowed_certificate_type_ids",
            "allowed_event_ids",
            "allowed_departments",
            "allowed_batches",
            "allowed_view_field_keys",
        ):
            if list_field in request.data and isinstance(request.data[list_field], list):
                setattr(fp, list_field, [str(x) for x in request.data[list_field]])
        if "max_batch_size" in request.data:
            fp.max_batch_size = max(1, min(5000, int(request.data["max_batch_size"])))
        fp.save()
        record_audit(
            action="faculty_permissions_updated",
            request=request,
            target_type="FacultyPermission",
            target_id=str(user.id),
            details={bf: getattr(fp, bf) for bf in bool_fields},
        )
        return Response({"user": _serialize_user(user)})


class AdminResetPasswordIssueView(APIView):
    permission_classes = [IsAdminRole]

    def post(self, request, user_id):
        ok, err_resp = _verify_explicit_reauth(request)
        if not ok:
            return err_resp
        user = User.objects.filter(id=user_id).first()
        if not user:
            return Response({"detail": "User not found."}, status=status.HTTP_404_NOT_FOUND)
        raw_token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        PasswordResetToken.objects.create(
            user=user,
            token_hash=token_hash,
            expires_at=timezone.now() + timedelta(minutes=30),
        )
        record_audit(action="admin_issued_reset_token", request=request, target_type="User", target_id=str(user.id))
        return Response({"reset_token": raw_token, "expires_in_minutes": 30})


class ReauthenticateView(APIView):
    """Explicit Zero-Trust re-authentication before sensitive Admin/Faculty operations."""

    permission_classes = [IsActivePortalUser]
    allow_pending_password_change = True
    allow_pending_mfa_onboarding = True

    def post(self, request):
        throttled = _check_auth_throttle(request, scope="reauth", user=request.user)
        if throttled is not None:
            return throttled
        pw = str(request.data.get("password", ""))
        totp_code = str(request.data.get("totp_code", "")).strip()
        backup_code = str(request.data.get("backup_code", "")).strip()
        if not request.user.check_password(pw):
            _record_credential_failure(request, scope="reauth", user=request.user, audit_action="reauth_failed")
            return Response({"detail": "Invalid password."}, status=status.HTTP_401_UNAUTHORIZED)
        if request.user.role == UserRole.ADMIN and request.user.mfa_enabled:
            mfa_ok, reason = _verify_totp_or_backup(request.user, totp_code, backup_code)
            if not mfa_ok:
                _record_credential_failure(
                    request,
                    scope="reauth",
                    user=request.user,
                    audit_action="reauth_mfa_replay" if reason == "totp_replay" else "reauth_mfa_failed",
                )
                detail = (
                    "This TOTP code has already been used. Wait for the next 30-second code."
                    if reason == "totp_replay"
                    else "Valid MFA code or recovery code required."
                )
                return Response({"detail": detail}, status=status.HTTP_401_UNAUTHORIZED)
        _clear_auth_failures(request.user, scope="reauth", request=request)
        request.session["explicit_reauth_at"] = timezone.now().timestamp()
        record_audit(action="reauth_succeeded", request=request, actor=request.user)
        return Response({"reauthenticated": True})


class MfaBackupCodesView(APIView):
    """Manage single-use Argon2-hashed TOTP recovery codes (shown strictly once upon generation)."""

    permission_classes = [IsActivePortalUser]

    def get(self, request):
        if request.user.role != UserRole.ADMIN:
            return Response({"detail": "Available for Administrators only."}, status=status.HTTP_403_FORBIDDEN)
        unused = TOTPBackupCode.objects.filter(user=request.user, used_at__isnull=True).count()
        used = TOTPBackupCode.objects.filter(user=request.user, used_at__isnull=False).count()
        return Response({
            "mfa_enabled": request.user.mfa_enabled,
            "remaining_count": unused,
            "used_count": used,
            "codes_retrievable": False,
            "detail": "Recovery codes are securely protected on the server and cannot be retrieved in plaintext after generation.",
        })

    def post(self, request):
        if request.user.role != UserRole.ADMIN:
            return Response({"detail": "Available for Administrators only."}, status=status.HTTP_403_FORBIDDEN)
        if not request.user.mfa_enabled:
            return Response({"detail": "Enable TOTP MFA before generating backup recovery codes."}, status=status.HTTP_400_BAD_REQUEST)
        ok, err_resp = _verify_explicit_reauth(request)
        if not ok:
            return err_resp
        plain_codes = _generate_backup_codes_for_user(request.user)
        revoked = _sync_session_and_revoke_others(request, request.user, revoke_others=True)
        request.session.pop("explicit_reauth_at", None)
        record_audit(
            action="mfa_backup_codes_generated",
            request=request,
            actor=request.user,
            details={"count": len(plain_codes), "revoked_other_sessions": revoked},
        )
        return Response({
            "backup_codes": plain_codes,
            "remaining_count": len(plain_codes),
            "revoked_other_sessions": revoked,
        })


class UserSessionsView(APIView):
    """List active portal sessions for the authenticated user without exposing session tokens."""

    permission_classes = [IsActivePortalUser]

    def get(self, request):
        if request.user.role not in (UserRole.FACULTY, UserRole.ADMIN):
            return Response({"detail": "Available for Faculty and Admin only."}, status=status.HTTP_403_FORBIDDEN)
        cur_key = getattr(request.session, "session_key", None)
        sessions = UserSession.objects.filter(user=request.user, is_revoked=False).order_by("-last_seen_at")[:25]
        return Response({
            "results": [
                {
                    "id": str(s.id),
                    "ip_address": s.ip_address or "—",
                    "user_agent": s.user_agent or "Browser Session",
                    "created_at": s.created_at.isoformat(),
                    "last_seen_at": s.last_seen_at.isoformat(),
                    "is_current": bool(cur_key and s.session_key == cur_key),
                }
                for s in sessions
            ]
        })


class RevokeOtherSessionsView(APIView):
    """Revoke all other active sessions for the current user while keeping this session intact."""

    permission_classes = [IsActivePortalUser]

    def post(self, request):
        if request.user.role not in (UserRole.FACULTY, UserRole.ADMIN):
            return Response({"detail": "Available for Faculty and Admin only."}, status=status.HTTP_403_FORBIDDEN)
        cur_key = getattr(request.session, "session_key", None)
        revoked = UserSession.objects.filter(user=request.user, is_revoked=False).exclude(session_key=cur_key or "").update(is_revoked=True)
        record_audit(
            action="user_revoked_other_sessions",
            request=request,
            actor=request.user,
            details={"revoked_count": revoked},
        )
        return Response({"revoked_sessions": revoked})


class AdminRevokeSessionsView(APIView):
    permission_classes = [IsAdminRole]

    def post(self, request, user_id):
        if not has_recent_reauth(request):
            return Response({"detail": "Re-authentication required.", "reauth_required": True}, status=status.HTTP_403_FORBIDDEN)
        count = UserSession.objects.filter(user_id=user_id, is_revoked=False).update(is_revoked=True)
        record_audit(action="sessions_revoked", request=request, target_type="User", target_id=str(user_id), details={"revoked_count": count})
        return Response({"revoked_sessions": count})


class AdminRotateKeysView(APIView):
    """Re-wrap all encrypted workbooks, certificates, and MFA secrets under ACTIVE_KEY_VERSION."""

    permission_classes = [IsAdminRole]

    def post(self, request):
        if not has_recent_reauth(request):
            return Response({"detail": "Re-authentication required.", "reauth_required": True}, status=status.HTTP_403_FORBIDDEN)
        from apps.accounts.storage_backend import private_storage
        from apps.certificates.models import IssuedCertificate, RequestAttachment
        from apps.masterdata.models import ConnectorDevice, MasterWorkbook

        active_ver, _ = get_keyring()
        rotated_workbooks = 0
        rotated_certs = 0
        rotated_attachments = 0
        rotated_mfa = 0
        rotated_connectors = 0

        for mw in MasterWorkbook.objects.exclude(encrypted_storage_name=""):
            key = f"workbooks/{mw.encrypted_storage_name}"
            if private_storage.exists(key):
                private_storage.put_bytes(key, rotate_envelope(private_storage.get_bytes(key), f"workbook:{mw.id}".encode("utf-8")))
                rotated_workbooks += 1

        for ic in IssuedCertificate.objects.exclude(storage_name=""):
            key = f"issued/{ic.storage_name}"
            if private_storage.exists(key):
                private_storage.put_bytes(key, rotate_envelope(private_storage.get_bytes(key), f"issued:{ic.id}".encode("utf-8")))
                rotated_certs += 1

        for att in RequestAttachment.objects.exclude(storage_name=""):
            if att.storage_name.endswith(".enc"):
                key = f"attachments/{att.storage_name}"
                if private_storage.exists(key):
                    private_storage.put_bytes(key, rotate_envelope(private_storage.get_bytes(key), f"attachment:{att.id}".encode("utf-8")))
                    rotated_attachments += 1

        for u in User.objects.exclude(mfa_secret_enc=""):
            sec = decrypt_text(u.mfa_secret_enc, f"mfa:{u.id}")
            u.mfa_secret_enc = encrypt_text(sec, f"mfa:{u.id}")
            u.save(update_fields=["mfa_secret_enc"])
            rotated_mfa += 1

        for dev in ConnectorDevice.objects.exclude(shared_secret_enc=""):
            sec = decrypt_text(dev.shared_secret_enc, f"connector:{dev.device_id}")
            dev.shared_secret_enc = encrypt_text(sec, f"connector:{dev.device_id}")
            dev.save(update_fields=["shared_secret_enc"])
            rotated_connectors += 1

        record_audit(
            action="encryption_keys_rotated",
            request=request,
            details={
                "active_key_version": active_ver,
                "workbooks": rotated_workbooks,
                "certificates": rotated_certs,
                "attachments": rotated_attachments,
                "mfa": rotated_mfa,
                "connectors": rotated_connectors,
            },
        )
        return Response({
            "active_key_version": active_ver,
            "rotated_workbooks": rotated_workbooks,
            "rotated_certificates": rotated_certs,
            "rotated_attachments": rotated_attachments,
            "rotated_mfa": rotated_mfa,
            "rotated_connectors": rotated_connectors,
        })


class AdminUserRestoreView(APIView):
    """Restore a soft-deleted account."""

    permission_classes = [IsAdminRole]

    def post(self, request, user_id):
        def _restore():
            if connection.vendor == "sqlite":
                User.objects.filter(id=request.user.id).update(is_active=True)
            user = User.objects.select_for_update().filter(id=user_id, is_deleted=True).first()
            if not user:
                return None, Response({"detail": "Soft-deleted account not found."}, status=status.HTTP_404_NOT_FOUND)
            target_username = _original_deleted_username(user)
            if (
                User.objects.select_for_update()
                .filter(username__iexact=target_username, is_deleted=False)
                .exclude(id=user.id)
                .exists()
            ):
                return None, Response(
                    {"detail": "Cannot restore deleted account because another active user already uses that identifier."},
                    status=status.HTTP_409_CONFLICT,
                )
            user.username = target_username
            user.is_deleted = False
            user.is_active = True
            user.deleted_at = None
            user.deleted_by = None
            user.save(update_fields=["username", "is_deleted", "is_active", "deleted_at", "deleted_by"])
            return user, None

        user, err_resp = run_atomic_with_retry(_restore)
        if err_resp is not None:
            return err_resp
        record_audit(action="user_restored", request=request, target_type="User", target_id=str(user.id))
        return Response({"user": _serialize_user(user)})


class AdminUserHistoryView(APIView):
    """Review audit history for a specific account."""

    permission_classes = [IsAdminRole]

    def get(self, request, user_id):
        logs = AuditLog.objects.filter(Q(actor_id=str(user_id)) | Q(target_id=str(user_id)))[:50]
        return Response({
            "results": [
                {
                    "id": str(l.id),
                    "timestamp": l.timestamp.isoformat(),
                    "action": l.action,
                    "actor_identifier": l.actor_identifier,
                    "success": l.success,
                    "details": l.details,
                }
                for l in logs
            ]
        })


class AdminPasswordResetRequestListView(APIView):
    """List pending and reviewed faculty password-reset requests for Administrator review."""

    permission_classes = [IsAdminRole]

    def get(self, request):
        status_f = request.query_params.get("status", "").strip().upper()
        qs = PasswordResetRequest.objects.select_related("user", "reviewed_by").all()
        if status_f:
            qs = qs.filter(status=status_f)
        return Response({
            "results": [
                {
                    "id": str(r.id),
                    "user_id": str(r.user_id) if r.user_id else None,
                    "username": r.user.username if r.user else "",
                    "full_name": r.user.full_name if r.user else "",
                    "email": r.user.email if r.user else "",
                    "role": r.user.role if r.user else "",
                    "department": r.user.department if r.user else "",
                    "requested_identifier": r.requested_identifier,
                    "status": r.status,
                    "reviewed_by": r.reviewed_by.full_name if r.reviewed_by else None,
                    "reviewed_at": r.reviewed_at.isoformat() if r.reviewed_at else None,
                    "rejection_reason": r.rejection_reason,
                    "ip_address": r.ip_address,
                    "created_at": r.created_at.isoformat(),
                }
                for r in qs[:100]
            ]
        })


class AdminPasswordResetDecisionView(APIView):
    """Administrator approval or rejection of a faculty password-reset request."""

    permission_classes = [IsAdminRole]

    def post(self, request, req_id):
        ok, err_resp = _verify_explicit_reauth(request)
        if not ok:
            return err_resp

        decision = str(request.data.get("decision", "")).strip().lower()
        reason = str(request.data.get("reason", "")).strip()
        if decision not in ("approve", "reject"):
            return Response({"detail": "Invalid decision. Use 'approve' or 'reject'."}, status=status.HTTP_400_BAD_REQUEST)

        def _decide():
            if connection.vendor == "sqlite":
                User.objects.filter(id=request.user.id).update(is_active=True)
            # Avoid select_related("user") here: nullable FK generates LEFT OUTER JOIN,
            # which PostgreSQL rejects with NotSupportedError under FOR UPDATE.
            pr_qs = PasswordResetRequest.objects.filter(id=req_id)
            if connection.features.has_select_for_update:
                pr_qs = pr_qs.select_for_update()
            pr = pr_qs.first()
            if not pr:
                return {"detail": "Password reset request not found."}, status.HTTP_404_NOT_FOUND, None
            if pr.status != PasswordResetRequestStatus.PENDING:
                return {"detail": f"Request already {pr.status.lower()}."}, status.HTTP_400_BAD_REQUEST, None

            if decision == "approve":
                target_user = User.objects.filter(id=pr.user_id).first() if pr.user_id else None
                if not target_user or not target_user.can_authenticate_portal():
                    return {"detail": "Associated user account is inactive or missing."}, status.HTTP_400_BAD_REQUEST, None
                raw_token = secrets.token_urlsafe(32)
                token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
                PasswordResetToken.objects.create(
                    user=target_user,
                    token_hash=token_hash,
                    expires_at=timezone.now() + timedelta(minutes=30),
                )
                pr.status = PasswordResetRequestStatus.APPROVED
                pr.reviewed_by = request.user
                pr.reviewed_at = timezone.now()
                pr.save(update_fields=["status", "reviewed_by", "reviewed_at"])
                Notification.objects.create(
                    recipient=target_user,
                    title="Password Reset Approved",
                    message="An administrator approved your password reset request. Use the issued single-use reset token within 30 minutes.",
                )
                return (
                    {"status": pr.status, "reset_token": raw_token, "expires_in_minutes": 30},
                    status.HTTP_200_OK,
                    {
                        "action": "admin_approved_password_reset",
                        "target_type": "PasswordResetRequest",
                        "target_id": str(pr.id),
                        "details": {"target_user": target_user.username},
                    },
                )

            pr.status = PasswordResetRequestStatus.REJECTED
            pr.rejection_reason = reason or "Identity could not be verified."
            pr.reviewed_by = request.user
            pr.reviewed_at = timezone.now()
            pr.save(update_fields=["status", "rejection_reason", "reviewed_by", "reviewed_at"])
            return (
                {"status": pr.status},
                status.HTTP_200_OK,
                {
                    "action": "admin_rejected_password_reset",
                    "target_type": "PasswordResetRequest",
                    "target_id": str(pr.id),
                    "details": {"reason": pr.rejection_reason},
                },
            )

        payload, code_status, audit_info = run_atomic_with_retry(_decide)
        if audit_info:
            record_audit(request=request, **audit_info)
        return Response(payload, status=code_status)


def _sync_or_provision_student_user(lookup: dict) -> User:
    """Create or sync a Student User strictly from verified Master Data (never inventing master attributes)."""
    reg_no = lookup["register_number"]
    with transaction.atomic():
        user = User.objects.filter(registration_number__iexact=reg_no, role=UserRole.STUDENT, is_deleted=False).first()
        if user is None:
            for stale in User.objects.select_for_update().filter(username__iexact=reg_no, is_deleted=True):
                _tombstone_deleted_username(stale)
                stale.save(update_fields=["username", "registration_number"])
            user = User(
                username=reg_no,
                role=UserRole.STUDENT,
                registration_number=reg_no,
                full_name=lookup["full_name"],
                department=lookup.get("department", ""),
                email=lookup.get("email", ""),
                is_active=True,
            )
            user.set_unusable_password()
            user.save()
        else:
            changed_fields = []
            for attr, val in (
                ("registration_number", reg_no),
                ("full_name", lookup["full_name"]),
                ("department", lookup.get("department", "")),
                ("email", lookup.get("email", "")),
            ):
                if getattr(user, attr) != val:
                    setattr(user, attr, val)
                    changed_fields.append(attr)
            if user.has_usable_password():
                user.set_unusable_password()
                changed_fields.append("password")
            if changed_fields:
                user.save(update_fields=changed_fields)
    return user


class StudentLoginInitiateView(APIView):
    """Direct master-data-verified student login using Register Number and Full Name only."""

    permission_classes = [AllowAny]

    def post(self, request):
        host_portal = resolve_portal_from_request(request)
        if host_portal in ("FACULTY", "ADMIN"):
            return Response({"detail": "Student login is only permitted on the Student Portal."}, status=status.HTTP_403_FORBIDDEN)
        reg_no = str(request.data.get("register_number", "")).strip()
        full_name = str(request.data.get("full_name", "")).strip()
        ip = get_client_ip(request)

        if not reg_no or not full_name:
            return Response({"detail": "Register number and full name are required."}, status=status.HTTP_400_BAD_REQUEST)

        max_failures = max(1, int(getattr(settings, "LOGIN_MAX_FAILURES", 10) or 10))
        window_start = timezone.now() - timedelta(minutes=10)
        recent_ip = LoginAttempt.objects.filter(
            identifier=f"stu_ip:{ip}", succeeded=False, created_at__gte=window_start
        ).count()
        stu_ident = f"stu_reg:{reg_no.casefold()}"
        recent_reg = _count_consecutive_failures(stu_ident, window_start)
        if recent_ip >= max(60, max_failures * 5) or recent_reg >= max_failures:
            record_audit(
                action="student_login_rate_limited",
                request=request,
                actor_identifier=reg_no,
                success=False,
            )
            return Response(
                {"detail": "Too many verification attempts. Please try again later."},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        uniform_err = "Unable to verify student identity. Check your register number and full name."

        if User.objects.filter(
            Q(username__iexact=reg_no) | Q(registration_number__iexact=reg_no),
            is_deleted=False,
        ).exclude(role=UserRole.STUDENT).exists():
            LoginAttempt.objects.create(identifier=f"stu_ip:{ip}", ip_address=ip, succeeded=False)
            LoginAttempt.objects.create(identifier=f"stu_reg:{reg_no.casefold()}", ip_address=ip, succeeded=False)
            record_audit(
                action="student_login_non_student_blocked",
                request=request,
                actor_identifier=reg_no,
                success=False,
            )
            return Response({"detail": uniform_err}, status=status.HTTP_401_UNAUTHORIZED)

        lookup = verify_student_via_official_source(reg_no, full_name)
        if not lookup.get("available", True):
            return Response(
                {"detail": "Official student verification service is temporarily unavailable. Please try again later."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        if not lookup.get("matched"):
            LoginAttempt.objects.create(identifier=f"stu_ip:{ip}", ip_address=ip, succeeded=False)
            LoginAttempt.objects.create(identifier=f"stu_reg:{reg_no.casefold()}", ip_address=ip, succeeded=False)
            record_audit(
                action="student_login_identity_mismatch",
                request=request,
                actor_identifier=reg_no,
                success=False,
            )
            return Response({"detail": uniform_err}, status=status.HTTP_401_UNAUTHORIZED)

        existing_user = User.objects.filter(
            registration_number__iexact=lookup["register_number"],
            role=UserRole.STUDENT,
            is_deleted=False,
        ).first()
        if existing_user and not existing_user.can_authenticate_portal():
            return Response({"detail": "Student account is deactivated or suspended."}, status=status.HTTP_403_FORBIDDEN)

        user = _sync_or_provision_student_user(lookup)
        _sync_session_and_revoke_others(
            request,
            user,
            mfa_verified=False,
            explicit_reauth=False,
            revoke_others=False,
        )
        LoginAttempt.objects.create(identifier=f"stu_reg:{lookup['register_number'].casefold()}", ip_address=ip, succeeded=True)
        record_audit(
            action="student_login_succeeded",
            request=request,
            actor=user,
        )
        return Response({"user": _serialize_user(user)}, status=status.HTTP_200_OK)


class StudentLoginVerifyView(APIView):
    """Deprecated secondary OTP student verification endpoint (disabled; direct reg_no + full_name sign-in)."""

    permission_classes = [AllowAny]

    def post(self, request):
        return Response(
            {"detail": "Secondary student verification is not enabled. Sign in with Register Number and Full Name."},
            status=status.HTTP_404_NOT_FOUND,
        )


class PortalContextView(APIView):
    """Return the active portal role and role-scoped portal hostnames for the current request."""

    permission_classes = [AllowAny]

    def get(self, request):
        portal = resolve_portal_from_request(request)
        scheme = "https" if request.is_secure() else "http"
        env_label = str(getattr(settings, "ENVIRONMENT_LABEL", "PRODUCTION") or "PRODUCTION").strip()
        is_staging = "production" not in env_label.lower()
        is_authenticated = bool(
            getattr(request, "user", None)
            and getattr(request.user, "is_authenticated", False)
            and getattr(request.user, "is_active", False)
            and not getattr(request.user, "is_suspended", False)
            and not getattr(request.user, "is_deleted", False)
        )
        is_authed_admin = (
            is_authenticated
            and getattr(request.user, "role", None) == UserRole.ADMIN
        )
        # Never advertise Admin or Faculty portal entry points on Student/default routes
        if portal == "ADMIN" or is_authed_admin:
            portals = {
                "student": f"{scheme}://{getattr(settings, 'STUDENT_PORTAL_HOST', 'student.localhost')}",
                "faculty": f"{scheme}://{getattr(settings, 'FACULTY_PORTAL_HOST', 'faculty.localhost')}",
                "admin": f"{scheme}://{getattr(settings, 'ADMIN_PORTAL_HOST', 'admin.localhost')}",
            }
        elif portal == "FACULTY":
            portals = {
                "faculty": f"{scheme}://{getattr(settings, 'FACULTY_PORTAL_HOST', 'faculty.localhost')}",
            }
        else:
            portals = {
                "student": f"{scheme}://{getattr(settings, 'STUDENT_PORTAL_HOST', 'student.localhost')}",
            }
        from apps.masterdata.views import get_portal_configuration

        cfg = get_portal_configuration()
        notice_payload = None
        if any(
            (
                cfg.privacy_notice_text,
                cfg.privacy_notice_url,
                cfg.grievance_officer_name,
                cfg.grievance_officer_contact,
                cfg.minor_consent_note,
            )
        ):
            notice_payload = {
                "text": cfg.privacy_notice_text,
                "url": cfg.privacy_notice_url,
                "officer_name": cfg.grievance_officer_name,
                "officer_contact": cfg.grievance_officer_contact,
                "minor_note": cfg.minor_consent_note,
            }

        return Response({
            "portal": portal,
            "authenticated": is_authenticated,
            "host": request.get_host(),
            "environment_label": env_label,
            "is_staging": is_staging,
            "portals": portals,
            "privacy_notice": notice_payload,
        })
