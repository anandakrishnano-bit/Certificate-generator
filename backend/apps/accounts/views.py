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
from django.core.mail import send_mail
from django.db import connection, transaction
from django.db.models import Q
from django.middleware.csrf import get_token
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.crypto_utils import decrypt_text, encrypt_text, get_keyring, rotate_envelope
from apps.accounts.middleware import resolve_portal_from_request
from apps.accounts.models import (
    FacultyPermission,
    LoginAttempt,
    PasswordResetRequest,
    PasswordResetRequestStatus,
    PasswordResetToken,
    StudentLoginChallenge,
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


def has_recent_reauth(request, max_age_seconds: int = 300, key: str = "explicit_reauth_at") -> bool:
    """Verify whether the current session completed explicit re-authentication recently."""
    ts = request.session.get(key)
    if not ts:
        return False
    return (timezone.now().timestamp() - float(ts)) <= max_age_seconds


def _check_auth_throttle(
    request,
    *,
    scope: str,
    user: User | None = None,
    identifier: str = "",
) -> Response | None:
    """Enforce account lockout and recent IP/scoped failure rate limits across credential endpoints."""
    ip = get_client_ip(request)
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
    recent_ip_failures = LoginAttempt.objects.filter(
        ip_address=ip, succeeded=False, created_at__gte=window_start
    ).count()
    recent_scope_failures = (
        LoginAttempt.objects.filter(
            identifier=eff_ident, succeeded=False, created_at__gte=window_start
        ).count()
        if user is not None
        else 0
    )
    if recent_ip_failures >= 20 or recent_scope_failures >= 10:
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
    """Atomically increment failed attempt counter, enforce lockout threshold, and log failure."""
    ip = get_client_ip(request)
    eff_ident = f"{scope}:{user.id}" if user is not None else str(identifier or scope)

    def _rec():
        if user is not None:
            if connection.vendor == "sqlite":
                User.objects.filter(id=user.id).update(is_active=user.is_active)
            locked_user = User.objects.select_for_update().filter(id=user.id).first()
            if locked_user is not None:
                locked_user.failed_login_attempts += 1
                if locked_user.failed_login_attempts >= getattr(settings, "LOGIN_MAX_FAILURES", 5):
                    lock_sec = getattr(settings, "LOGIN_LOCKOUT_SECONDS", 300)
                    locked_user.locked_until = timezone.now() + timedelta(seconds=lock_sec)
                locked_user.save(update_fields=["failed_login_attempts", "locked_until"])
        LoginAttempt.objects.create(identifier=eff_ident, ip_address=ip, succeeded=False)

    run_atomic_with_retry(_rec)
    record_audit(action=audit_action, request=request, actor=user, actor_identifier=eff_ident, success=False)


def _clear_auth_failures(user: User) -> None:
    def _clr():
        User.objects.filter(id=user.id).filter(Q(failed_login_attempts__gt=0) | Q(locked_until__isnull=False)).update(
            failed_login_attempts=0,
            locked_until=None,
        )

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
    _clear_auth_failures(request.user)
    request.session["explicit_reauth_at"] = timezone.now().timestamp()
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
        "is_deleted": u.is_deleted,
        "deleted_at": u.deleted_at.isoformat() if u.deleted_at else None,
        "mfa_enabled": u.mfa_enabled,
        "mfa_mandatory": u.role == UserRole.ADMIN,
        "mfa_enrollment_required": bool(u.role == UserRole.ADMIN and not u.mfa_enabled),
        "must_change_password": u.must_change_password,
        "faculty_permissions": fp_data,
    }
    if include_security_meta:
        data["mfa_backup_codes_remaining"] = TOTPBackupCode.objects.filter(user=u, used_at__isnull=True).count()
    return data


class CsrfInitView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        return Response({"csrfToken": get_token(request)})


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

        user_obj = (
            User.objects.filter(Q(username__iexact=identifier) | Q(registration_number__iexact=identifier))
            .order_by("date_joined")
            .first()
        )

        throttled = _check_auth_throttle(request, scope="login", user=user_obj, identifier=identifier)
        if throttled is not None:
            return throttled

        auth_user = None
        if user_obj is not None:
            auth_user = authenticate(request, username=user_obj.username, password=password)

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

        host_portal = resolve_portal_from_request(request)
        effective_portal = host_portal or (portal_hint if portal_hint in (UserRole.STUDENT, UserRole.FACULTY, UserRole.ADMIN) else None)
        if effective_portal and auth_user.role != effective_portal:
            record_audit(
                action="login_role_mismatch",
                request=request,
                actor=auth_user,
                success=False,
                details={"expected_portal": effective_portal, "actual_role": auth_user.role},
            )
            return Response({"detail": "Invalid credentials for this portal."}, status=status.HTTP_403_FORBIDDEN)

        # MFA check for Faculty / Admin when enabled (supports TOTP or single-use backup code)
        mfa_session_verified = False
        if auth_user.mfa_enabled:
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

        _clear_auth_failures(auth_user)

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
        request.user.failed_login_attempts = 0
        request.user.locked_until = None
        request.user.save(update_fields=["password", "must_change_password", "failed_login_attempts", "locked_until"])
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

        user_obj = User.objects.filter(
            Q(username__iexact=identifier) | Q(email__iexact=identifier) | Q(registration_number__iexact=identifier)
        ).first()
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
            if not tok or not tok.is_valid():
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
        if request.user.role not in (UserRole.FACULTY, UserRole.ADMIN):
            return Response({"detail": "MFA setup is available for Faculty and Administrator accounts."}, status=status.HTTP_403_FORBIDDEN)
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
        if request.user.role not in (UserRole.FACULTY, UserRole.ADMIN):
            return Response({"detail": "MFA setup is available for Faculty and Administrator accounts."}, status=status.HTTP_403_FORBIDDEN)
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
        page = max(1, int(request.query_params.get("page", 1) or 1))
        page_size = min(200, max(1, int(request.query_params.get("page_size", 50) or 50)))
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
                FacultyPermission.objects.create(faculty=new_user)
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
        if any(k in request.data for k in ("role", "is_active", "is_suspended", "reset_passcode")) and not has_recent_reauth(request):
            return Response(
                {"detail": "Re-authentication required for privilege or account status changes.", "reauth_required": True},
                status=status.HTTP_403_FORBIDDEN,
            )

        if "role" in request.data and request.data["role"] not in (UserRole.STUDENT, UserRole.FACULTY, UserRole.ADMIN):
            return Response({"detail": "Invalid user role."}, status=status.HTTP_400_BAD_REQUEST)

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

            demoting = "role" in request.data and str(request.data.get("role")) != UserRole.ADMIN
            disabling = request.data.get("is_active") is False or request.data.get("is_suspended") is True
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

            if bool(request.data.get("reset_passcode")) and user.role == UserRole.STUDENT:
                user.set_unusable_password()
                user.failed_login_attempts = 0
                user.locked_until = None
                user.save(update_fields=["password", "failed_login_attempts", "locked_until"])
                UserSession.objects.filter(user=user, is_revoked=False).update(is_revoked=True)
                return (
                    {
                        "user": _serialize_user(user),
                        "detail": "Student personal passcode cleared. Active sessions revoked; student may re-activate using registered email.",
                    },
                    status.HTTP_200_OK,
                    {
                        "action": "admin_reset_student_passcode",
                        "target_type": "User",
                        "target_id": str(user.id),
                        "details": {"username": user.username},
                    },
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
            if "is_active" in request.data:
                user.is_active = bool(request.data["is_active"])
            if "is_suspended" in request.data:
                user.is_suspended = bool(request.data["is_suspended"])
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
                    else "Valid MFA code or recovery code required."
                )
                return Response({"detail": detail}, status=status.HTTP_401_UNAUTHORIZED)
        _clear_auth_failures(request.user)
        request.session["explicit_reauth_at"] = timezone.now().timestamp()
        record_audit(action="reauth_succeeded", request=request, actor=request.user)
        return Response({"reauthenticated": True})


class MfaBackupCodesView(APIView):
    """Manage single-use Argon2-hashed TOTP recovery codes (shown strictly once upon generation)."""

    permission_classes = [IsActivePortalUser]

    def get(self, request):
        if request.user.role not in (UserRole.FACULTY, UserRole.ADMIN):
            return Response({"detail": "Available for Faculty and Admin only."}, status=status.HTTP_403_FORBIDDEN)
        unused = TOTPBackupCode.objects.filter(user=request.user, used_at__isnull=True).count()
        used = TOTPBackupCode.objects.filter(user=request.user, used_at__isnull=False).count()
        return Response({
            "mfa_enabled": request.user.mfa_enabled,
            "remaining_count": unused,
            "used_count": used,
            "codes_retrievable": False,
            "detail": "Recovery codes are Argon2-hashed on the server and cannot be retrieved in plaintext after generation.",
        })

    def post(self, request):
        if request.user.role not in (UserRole.FACULTY, UserRole.ADMIN):
            return Response({"detail": "Available for Faculty and Admin only."}, status=status.HTTP_403_FORBIDDEN)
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
        from pathlib import Path
        from apps.certificates.models import IssuedCertificate
        from apps.masterdata.models import MasterWorkbook

        active_ver, _ = get_keyring()
        rotated_workbooks = 0
        rotated_certs = 0
        rotated_mfa = 0

        for mw in MasterWorkbook.objects.all():
            p = Path(settings.PRIVATE_STORAGE_ROOT) / "workbooks" / mw.encrypted_storage_name
            if p.exists():
                p.write_bytes(rotate_envelope(p.read_bytes(), f"workbook:{mw.id}".encode("utf-8")))
                rotated_workbooks += 1

        for ic in IssuedCertificate.objects.all():
            p = Path(settings.PRIVATE_STORAGE_ROOT) / "issued" / ic.storage_name
            if p.exists():
                p.write_bytes(rotate_envelope(p.read_bytes(), f"issued:{ic.id}".encode("utf-8")))
                rotated_certs += 1

        for u in User.objects.exclude(mfa_secret_enc=""):
            sec = decrypt_text(u.mfa_secret_enc, f"mfa:{u.id}")
            u.mfa_secret_enc = encrypt_text(sec, f"mfa:{u.id}")
            u.save(update_fields=["mfa_secret_enc"])
            rotated_mfa += 1

        record_audit(
            action="encryption_keys_rotated",
            request=request,
            details={"active_key_version": active_ver, "workbooks": rotated_workbooks, "certificates": rotated_certs, "mfa": rotated_mfa},
        )
        return Response({"active_key_version": active_ver, "rotated_workbooks": rotated_workbooks, "rotated_certificates": rotated_certs, "rotated_mfa": rotated_mfa})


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
        pr = PasswordResetRequest.objects.select_related("user").filter(id=req_id).first()
        if not pr:
            return Response({"detail": "Password reset request not found."}, status=status.HTTP_404_NOT_FOUND)
        if pr.status != PasswordResetRequestStatus.PENDING:
            return Response({"detail": f"Request already {pr.status.lower()}."}, status=status.HTTP_400_BAD_REQUEST)

        decision = str(request.data.get("decision", "")).strip().lower()
        reason = str(request.data.get("reason", "")).strip()

        if decision == "approve":
            if not pr.user or not pr.user.can_authenticate_portal():
                return Response({"detail": "Associated user account is inactive or missing."}, status=status.HTTP_400_BAD_REQUEST)
            raw_token = secrets.token_urlsafe(32)
            token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
            PasswordResetToken.objects.create(
                user=pr.user,
                token_hash=token_hash,
                expires_at=timezone.now() + timedelta(minutes=30),
            )
            pr.status = PasswordResetRequestStatus.APPROVED
            pr.reviewed_by = request.user
            pr.reviewed_at = timezone.now()
            pr.save(update_fields=["status", "reviewed_by", "reviewed_at"])
            Notification.objects.create(
                recipient=pr.user,
                title="Password Reset Approved",
                message="An administrator approved your password reset request. Use the issued single-use reset token within 30 minutes.",
            )
            record_audit(
                action="admin_approved_password_reset",
                request=request,
                target_type="PasswordResetRequest",
                target_id=str(pr.id),
                details={"target_user": pr.user.username},
            )
            return Response({
                "status": pr.status,
                "reset_token": raw_token,
                "expires_in_minutes": 30,
            })

        elif decision == "reject":
            pr.status = PasswordResetRequestStatus.REJECTED
            pr.rejection_reason = reason or "Identity could not be verified."
            pr.reviewed_by = request.user
            pr.reviewed_at = timezone.now()
            pr.save(update_fields=["status", "rejection_reason", "reviewed_by", "reviewed_at"])
            record_audit(
                action="admin_rejected_password_reset",
                request=request,
                target_type="PasswordResetRequest",
                target_id=str(pr.id),
                details={"reason": pr.rejection_reason},
            )
            return Response({"status": pr.status})

        return Response({"detail": "Invalid decision. Use 'approve' or 'reject'."}, status=status.HTTP_400_BAD_REQUEST)


def _mask_email(email: str) -> str:
    if not email or "@" not in email:
        return "registered institutional contact"
    local, dom = email.split("@", 1)
    return f"{local[:2]}***@{dom}"


def _sync_or_provision_student_user(lookup: dict, passcode: str | None = None) -> User:
    """Create or sync a Student User strictly from verified Master Data (never inventing master attributes)."""
    reg_no = lookup["register_number"]
    user = User.objects.filter(registration_number__iexact=reg_no, role=UserRole.STUDENT).first()
    if user is None:
        user = User(
            username=reg_no,
            role=UserRole.STUDENT,
            registration_number=reg_no,
            full_name=lookup["full_name"],
            department=lookup.get("department", ""),
            email=lookup.get("email", ""),
            is_active=True,
        )
        if passcode:
            user.set_password(passcode)
        else:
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
        if passcode:
            user.set_password(passcode)
            changed_fields.append("password")
        if changed_fields:
            user.save(update_fields=changed_fields)
    return user


def _validate_student_passcode(passcode: str, reg_no: str, full_name: str) -> str | None:
    p = str(passcode or "")
    if len(p) < 6:
        return "Personal student passcode must be at least 6 characters."
    if p.casefold() in (reg_no.strip().casefold(), full_name.strip().casefold()):
        return "Personal passcode cannot match your register number or full name."
    return None


def _smtp_otp_configured() -> bool:
    host = str(getattr(settings, "EMAIL_HOST", "") or "").strip()
    return bool(host and host.lower() != "localhost")


class StudentLoginInitiateView(APIView):
    """Hardened passwordless/passcode student login: rejects reg+name alone and enforces second factor."""

    permission_classes = [AllowAny]

    def post(self, request):
        host_portal = resolve_portal_from_request(request)
        if host_portal in ("FACULTY", "ADMIN"):
            return Response({"detail": "Student login is only permitted on the Student Portal."}, status=status.HTTP_403_FORBIDDEN)
        reg_no = str(request.data.get("register_number", "")).strip()
        full_name = str(request.data.get("full_name", "")).strip()
        passcode = str(request.data.get("passcode", ""))
        verification_email = str(request.data.get("verification_email", "")).strip()
        send_otp = bool(request.data.get("send_otp", False))
        ip = get_client_ip(request)

        if not reg_no or not full_name:
            return Response({"detail": "Register number and full name are required."}, status=status.HTTP_400_BAD_REQUEST)

        window_start = timezone.now() - timedelta(minutes=10)
        recent_ip = LoginAttempt.objects.filter(
            identifier=f"stu_ip:{ip}", succeeded=False, created_at__gte=window_start
        ).count()
        recent_reg = LoginAttempt.objects.filter(
            identifier=f"stu_reg:{reg_no.casefold()}", succeeded=False, created_at__gte=window_start
        ).count()
        if recent_ip >= 20 or recent_reg >= 8:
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

        if User.objects.filter(
            Q(username__iexact=reg_no) | Q(registration_number__iexact=reg_no)
        ).exclude(role=UserRole.STUDENT).exists():
            record_audit(
                action="student_login_non_student_blocked",
                request=request,
                actor_identifier=reg_no,
                success=False,
            )
            return Response({"detail": "Staff or Administrator accounts cannot sign in through Student login."}, status=status.HTTP_403_FORBIDDEN)

        lookup = verify_student_via_official_source(reg_no, full_name)
        if not lookup.get("available", True):
            return Response(
                {"detail": "Official student verification service is temporarily unavailable. Please try again later."},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )

        uniform_err = "Unable to verify student identity. Check your register number, full name, and personal passcode or registered email."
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
        ).first()
        if existing_user and not existing_user.can_authenticate_portal():
            return Response({"detail": "Student account is deactivated or suspended."}, status=status.HTTP_403_FORBIDDEN)

        master_email = str(lookup.get("email") or "").strip()

        passcode_established = False
        # Returning enrolled student: personal Argon2id passcode OR SMTP email OTP recovery is strictly required.
        if existing_user and existing_user.has_usable_password() and not send_otp:
            if not passcode or not existing_user.check_password(passcode):
                LoginAttempt.objects.create(identifier=f"stu_ip:{ip}", ip_address=ip, succeeded=False)
                LoginAttempt.objects.create(identifier=f"stu_reg:{reg_no.casefold()}", ip_address=ip, succeeded=False)
                record_audit(
                    action="student_login_passcode_failed",
                    request=request,
                    actor=existing_user,
                    actor_identifier=lookup["register_number"],
                    success=False,
                )
                return Response({"detail": uniform_err}, status=status.HTTP_401_UNAUTHORIZED)
            user = _sync_or_provision_student_user(lookup)
        else:
            # First-time enrollment (or SMTP OTP challenge): require exact match on official registered email
            if not master_email or not verification_email or verification_email.casefold() != master_email.casefold():
                LoginAttempt.objects.create(identifier=f"stu_ip:{ip}", ip_address=ip, succeeded=False)
                LoginAttempt.objects.create(identifier=f"stu_reg:{reg_no.casefold()}", ip_address=ip, succeeded=False)
                record_audit(
                    action="student_login_secondary_verification_failed",
                    request=request,
                    actor_identifier=lookup["register_number"],
                    success=False,
                )
                return Response({"detail": uniform_err}, status=status.HTTP_401_UNAUTHORIZED)

            # Enforce free SMTP Email OTP challenge when institutional SMTP is configured
            if _smtp_otp_configured() or send_otp:
                if not _smtp_otp_configured():
                    return Response(
                        {"detail": "Institutional email OTP delivery is not configured on this server. Sign in with your registered email and personal passcode."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                code = f"{secrets.randbelow(900000) + 100000}"
                masked = _mask_email(master_email)
                ch = StudentLoginChallenge.objects.create(
                    registration_number=lookup["register_number"],
                    full_name=lookup["full_name"],
                    code_hash=make_password(code),
                    delivery_channel="smtp_email",
                    masked_destination=masked,
                    expires_at=timezone.now() + timedelta(minutes=10),
                    ip_address=ip,
                )
                send_mail(
                    subject="CMS Student Login Verification Code",
                    message=(
                        f"Your CMS single-use verification code for register number "
                        f"{lookup['register_number']} is: {code}\n\nThis code expires in 10 minutes."
                    ),
                    from_email=getattr(settings, "DEFAULT_FROM_EMAIL", "noreply@unicert.local"),
                    recipient_list=[master_email],
                    fail_silently=False,
                )
                record_audit(
                    action="student_login_otp_issued",
                    request=request,
                    actor_identifier=lookup["register_number"],
                )
                return Response(
                    {
                        "otp_required": True,
                        "challenge_id": str(ch.id),
                        "masked_destination": masked,
                    },
                    status=status.HTTP_200_OK,
                )

            # Free zero-cost enrollment (no external SMTP): require registered email + new personal student passcode
            pw_err = _validate_student_passcode(passcode, lookup["register_number"], lookup["full_name"])
            if pw_err:
                return Response({"detail": pw_err, "needs_passcode_setup": True}, status=status.HTTP_400_BAD_REQUEST)
            user = _sync_or_provision_student_user(lookup, passcode=passcode)
            passcode_established = True

        revoked = _sync_session_and_revoke_others(
            request,
            user,
            mfa_verified=False,
            explicit_reauth=False,
            revoke_others=passcode_established,
        )
        LoginAttempt.objects.create(identifier=lookup["register_number"], ip_address=ip, succeeded=True)
        record_audit(
            action="student_login_succeeded",
            request=request,
            actor=user,
            details={"revoked_other_sessions": revoked} if passcode_established else None,
        )
        return Response({"user": _serialize_user(user)}, status=status.HTTP_200_OK)


class StudentLoginVerifyView(APIView):
    """Step 2 of SMTP OTP student verification: verify single-use OTP and optionally enroll personal passcode."""

    permission_classes = [AllowAny]

    def post(self, request):
        host_portal = resolve_portal_from_request(request)
        if host_portal in ("FACULTY", "ADMIN"):
            return Response({"detail": "Student login is only permitted on the Student Portal."}, status=status.HTTP_403_FORBIDDEN)
        challenge_id = str(request.data.get("challenge_id", "")).strip()
        code = str(request.data.get("code", "")).strip()
        new_passcode = str(request.data.get("passcode", ""))
        ip = get_client_ip(request)

        if not challenge_id or not code:
            return Response({"detail": "Verification challenge and code are required."}, status=status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            challenge = StudentLoginChallenge.objects.select_for_update().filter(id=challenge_id).first()
            if not challenge or not challenge.is_valid():
                return Response({"detail": "Verification challenge is invalid or expired."}, status=status.HTTP_401_UNAUTHORIZED)

            if not check_password(code, challenge.code_hash):
                challenge.attempts += 1
                challenge.save(update_fields=["attempts"])
                record_audit(
                    action="student_login_otp_failed",
                    request=request,
                    actor_identifier=challenge.registration_number,
                    success=False,
                )
                return Response({"detail": "Invalid verification code."}, status=status.HTTP_401_UNAUTHORIZED)

            challenge.used_at = timezone.now()
            challenge.save(update_fields=["used_at"])

        lookup = verify_student_via_official_source(challenge.registration_number, challenge.full_name)
        if not lookup.get("matched"):
            return Response({"detail": "Student record is no longer active in Master Data."}, status=status.HTTP_403_FORBIDDEN)

        existing = User.objects.filter(registration_number__iexact=lookup["register_number"], role=UserRole.STUDENT).first()
        if new_passcode:
            pw_err = _validate_student_passcode(new_passcode, lookup["register_number"], lookup["full_name"])
            if pw_err:
                return Response({"detail": pw_err}, status=status.HTTP_400_BAD_REQUEST)
        elif not existing or not existing.has_usable_password():
            return Response({"detail": "Set a personal student passcode (at least 6 characters) to complete verification."}, status=status.HTTP_400_BAD_REQUEST)

        user = _sync_or_provision_student_user(lookup, passcode=new_passcode or None)
        if not user.can_authenticate_portal():
            return Response({"detail": "Student account is deactivated or suspended."}, status=status.HTTP_403_FORBIDDEN)

        passcode_changed = bool(new_passcode)
        revoked = _sync_session_and_revoke_others(
            request,
            user,
            mfa_verified=False,
            explicit_reauth=False,
            revoke_others=passcode_changed,
        )
        LoginAttempt.objects.create(identifier=lookup["register_number"], ip_address=ip, succeeded=True)
        record_audit(
            action="student_login_succeeded",
            request=request,
            actor=user,
            details={"revoked_other_sessions": revoked} if passcode_changed else None,
        )
        return Response({"user": _serialize_user(user)})


class PortalContextView(APIView):
    """Return the active portal role and role-scoped portal hostnames for the current request."""

    permission_classes = [AllowAny]

    def get(self, request):
        portal = resolve_portal_from_request(request)
        scheme = "https" if request.is_secure() else "http"
        env_label = str(getattr(settings, "ENVIRONMENT_LABEL", "PRODUCTION") or "PRODUCTION").strip()
        is_staging = "production" not in env_label.lower()
        is_authed_admin = (
            getattr(request, "user", None)
            and getattr(request.user, "is_authenticated", False)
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
        return Response({
            "portal": portal,
            "host": request.get_host(),
            "environment_label": env_label,
            "is_staging": is_staging,
            "portals": portals,
        })
