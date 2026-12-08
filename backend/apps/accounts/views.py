"""Authentication, MFA TOTP, password reset, and Administrator user/permission management views."""

from __future__ import annotations

import hashlib
import secrets
from datetime import timedelta

import pyotp
from django.conf import settings
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import Q
from django.middleware.csrf import get_token
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.crypto_utils import decrypt_text, encrypt_text, get_keyring, rotate_envelope
from apps.accounts.models import (
    FacultyPermission,
    LoginAttempt,
    PasswordResetToken,
    TOTPBackupCode,
    User,
    UserRole,
    UserSession,
)
from apps.accounts.permissions import IsActivePortalUser, IsAdminRole
from apps.audit.models import AuditLog, Notification
from apps.audit.services import get_client_ip, record_audit
from django.contrib.auth.hashers import check_password, make_password


def has_recent_reauth(request, max_age_seconds: int = 300) -> bool:
    """Verify whether the current session completed explicit re-authentication recently."""
    ts = request.session.get("reauth_at")
    if not ts:
        return False
    return (timezone.now().timestamp() - float(ts)) <= max_age_seconds


def _serialize_user(u: User) -> dict:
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
        }

    return {
        "id": str(u.id),
        "username": u.username,
        "role": u.role,
        "registration_number": u.registration_number,
        "full_name": u.full_name or u.get_full_name() or u.username,
        "department": u.department,
        "email": u.email,
        "is_active": u.is_active,
        "is_suspended": u.is_suspended,
        "mfa_enabled": u.mfa_enabled,
        "must_change_password": u.must_change_password,
        "faculty_permissions": fp_data,
    }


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

        # IP-based rate limit check (last 5 minutes)
        window_start = timezone.now() - timedelta(minutes=5)
        recent_ip_failures = LoginAttempt.objects.filter(
            ip_address=ip, succeeded=False, created_at__gte=window_start
        ).count()
        if recent_ip_failures >= 20:
            record_audit(
                action="login_rate_limited",
                request=request,
                actor_identifier=identifier,
                success=False,
            )
            return Response(
                {"detail": "Too many failed login attempts. Please try again later."},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        user_obj = (
            User.objects.filter(Q(username__iexact=identifier) | Q(registration_number__iexact=identifier))
            .order_by("date_joined")
            .first()
        )

        if user_obj and user_obj.is_locked_out():
            LoginAttempt.objects.create(identifier=identifier, ip_address=ip, succeeded=False)
            record_audit(action="login_locked_out", request=request, actor_identifier=identifier, success=False)
            return Response(
                {"detail": "Account temporarily locked due to repeated failed attempts. Try again later."},
                status=status.HTTP_429_TOO_MANY_REQUESTS,
            )

        auth_user = None
        if user_obj is not None:
            auth_user = authenticate(request, username=user_obj.username, password=password)

        if auth_user is None or not auth_user.can_authenticate_portal():
            if user_obj is not None:
                user_obj.failed_login_attempts += 1
                if user_obj.failed_login_attempts >= getattr(settings, "LOGIN_MAX_FAILURES", 5):
                    lock_sec = getattr(settings, "LOGIN_LOCKOUT_SECONDS", 300)
                    user_obj.locked_until = timezone.now() + timedelta(seconds=lock_sec)
                user_obj.save(update_fields=["failed_login_attempts", "locked_until"])
            LoginAttempt.objects.create(identifier=identifier, ip_address=ip, succeeded=False)
            record_audit(action="login_failed", request=request, actor_identifier=identifier, success=False)
            # Uniform response prevents credential enumeration
            return Response({"detail": "Invalid credentials."}, status=status.HTTP_401_UNAUTHORIZED)

        if portal_hint in (UserRole.STUDENT, UserRole.FACULTY, UserRole.ADMIN) and auth_user.role != portal_hint:
            # Allow Admin into Faculty/Admin if needed? Strict portal separation is cleaner:
            if not (portal_hint == UserRole.FACULTY and auth_user.role == UserRole.ADMIN):
                record_audit(action="login_role_mismatch", request=request, actor=auth_user, success=False)
                return Response({"detail": "Invalid credentials."}, status=status.HTTP_401_UNAUTHORIZED)

        # MFA check for Faculty / Admin when enabled (supports TOTP or single-use backup code)
        if auth_user.mfa_enabled:
            backup_code = str(request.data.get("backup_code", "")).strip()
            if not totp_code and not backup_code:
                return Response({"mfa_required": True, "detail": "Verification code required."}, status=status.HTTP_200_OK)
            mfa_ok = False
            if totp_code:
                secret = decrypt_text(auth_user.mfa_secret_enc, f"mfa:{auth_user.id}")
                mfa_ok = pyotp.TOTP(secret).verify(totp_code, valid_window=1)
            elif backup_code:
                for bc in TOTPBackupCode.objects.filter(user=auth_user, used_at__isnull=True):
                    if check_password(backup_code, bc.code_hash):
                        bc.used_at = timezone.now()
                        bc.save(update_fields=["used_at"])
                        mfa_ok = True
                        break
            if not mfa_ok:
                LoginAttempt.objects.create(identifier=identifier, ip_address=ip, succeeded=False)
                record_audit(action="login_mfa_failed", request=request, actor=auth_user, success=False)
                return Response({"detail": "Invalid verification code."}, status=status.HTTP_401_UNAUTHORIZED)

        auth_user.failed_login_attempts = 0
        auth_user.locked_until = None
        auth_user.save(update_fields=["failed_login_attempts", "locked_until"])

        # Django login() performs session key rotation (cycle_key) against session fixation
        login(request, auth_user)
        request.session["reauth_at"] = timezone.now().timestamp()
        if request.session.session_key:
            UserSession.objects.update_or_create(
                session_key=request.session.session_key,
                defaults={
                    "user": auth_user,
                    "ip_address": ip,
                    "user_agent": str(request.META.get("HTTP_USER_AGENT", ""))[:250],
                    "is_revoked": False,
                },
            )
        LoginAttempt.objects.create(identifier=identifier, ip_address=ip, succeeded=True)
        record_audit(action="login_succeeded", request=request, actor=auth_user, success=True)
        return Response({"user": _serialize_user(auth_user)})


class LogoutView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        record_audit(action="logout", request=request, actor=request.user, success=True)
        logout(request)
        return Response({"detail": "Logged out."})


class MeView(APIView):
    permission_classes = [IsActivePortalUser]

    def get(self, request):
        unread = Notification.objects.filter(recipient=request.user, is_read=False).count()
        return Response({"user": _serialize_user(request.user), "unread_notifications": unread})


class ChangePasswordView(APIView):
    permission_classes = [IsActivePortalUser]

    def post(self, request):
        current_pw = str(request.data.get("current_password", ""))
        new_pw = str(request.data.get("new_password", ""))
        if not request.user.check_password(current_pw):
            return Response({"detail": "Current password is incorrect."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            validate_password(new_pw, request.user)
        except DjangoValidationError as exc:
            return Response({"detail": " ".join(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)
        request.user.set_password(new_pw)
        request.user.must_change_password = False
        request.user.save(update_fields=["password", "must_change_password"])
        login(request, request.user)  # Rotate session after password change
        record_audit(action="password_changed", request=request, actor=request.user)
        return Response({"detail": "Password updated successfully."})


class ForgotPasswordRequestView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        identifier = str(request.data.get("identifier", "")).strip()
        ip = get_client_ip(request)
        recent = LoginAttempt.objects.filter(
            identifier=f"reset:{ip}", created_at__gte=timezone.now() - timedelta(minutes=10)
        ).count()
        if recent >= 10:
            return Response(
                {"detail": "If an eligible account exists, reset instructions have been issued."},
                status=status.HTTP_200_OK,
            )
        LoginAttempt.objects.create(identifier=f"reset:{ip}", ip_address=ip, succeeded=True)

        user_obj = User.objects.filter(
            Q(username__iexact=identifier) | Q(registration_number__iexact=identifier)
        ).first()
        if user_obj and user_obj.can_authenticate_portal():
            raw_token = secrets.token_urlsafe(32)
            token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
            PasswordResetToken.objects.create(
                user=user_obj,
                token_hash=token_hash,
                expires_at=timezone.now() + timedelta(minutes=15),
            )
            record_audit(action="password_reset_requested", request=request, actor=user_obj)
            # In production email delivery sends raw_token; never leak token in unauthenticated response
        return Response(
            {"detail": "If an eligible account exists, reset instructions have been sent to the registered institutional contact."},
            status=status.HTTP_200_OK,
        )


class PasswordResetConfirmView(APIView):
    permission_classes = [AllowAny]

    def post(self, request):
        raw_token = str(request.data.get("token", "")).strip()
        new_pw = str(request.data.get("new_password", ""))
        if not raw_token or not new_pw:
            return Response({"detail": "Token and new password are required."}, status=status.HTTP_400_BAD_REQUEST)
        token_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()
        tok = PasswordResetToken.objects.select_related("user").filter(token_hash=token_hash).first()
        if not tok or not tok.is_valid():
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
        record_audit(action="password_reset_completed", request=request, actor=tok.user)
        return Response({"detail": "Password has been reset. You may now sign in."})


class MfaSetupView(APIView):
    permission_classes = [IsActivePortalUser]

    def post(self, request):
        if request.user.role not in (UserRole.FACULTY, UserRole.ADMIN):
            return Response({"detail": "MFA setup is available for Faculty and Administrator accounts."}, status=status.HTTP_403_FORBIDDEN)
        secret = pyotp.random_base32()
        request.user.mfa_secret_enc = encrypt_text(secret, f"mfa:{request.user.id}")
        request.user.save(update_fields=["mfa_secret_enc"])
        uri = pyotp.TOTP(secret).provisioning_uri(
            name=request.user.email or request.user.username,
            issuer_name="SIS-KARE Certificate Portal",
        )
        return Response({"provisioning_uri": uri, "secret": secret})


class MfaEnableView(APIView):
    permission_classes = [IsActivePortalUser]

    def post(self, request):
        code = str(request.data.get("code", "")).strip()
        if not request.user.mfa_secret_enc:
            return Response({"detail": "Initialize MFA setup first."}, status=status.HTTP_400_BAD_REQUEST)
        secret = decrypt_text(request.user.mfa_secret_enc, f"mfa:{request.user.id}")
        if not pyotp.TOTP(secret).verify(code, valid_window=1):
            return Response({"detail": "Invalid verification code."}, status=status.HTTP_400_BAD_REQUEST)
        request.user.mfa_enabled = True
        request.user.save(update_fields=["mfa_enabled"])
        record_audit(action="mfa_enabled", request=request, actor=request.user)
        return Response({"detail": "MFA enabled."})


class AdminUserListCreateView(APIView):
    permission_classes = [IsAdminRole]

    def get(self, request):
        role_filter = request.query_params.get("role", "").strip().upper()
        q = request.query_params.get("q", "").strip()
        qs = User.objects.all().order_by("role", "registration_number", "username")
        if role_filter in (UserRole.STUDENT, UserRole.FACULTY, UserRole.ADMIN):
            qs = qs.filter(role=role_filter)
        if q:
            qs = qs.filter(
                Q(username__icontains=q)
                | Q(registration_number__icontains=q)
                | Q(full_name__icontains=q)
                | Q(department__icontains=q)
            )
        return Response({"results": [_serialize_user(u) for u in qs[:200]]})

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
        if User.objects.filter(username__iexact=username).exists():
            return Response({"detail": "User with that identifier already exists."}, status=status.HTTP_409_CONFLICT)

        # Require explicit password or generate strong random one-time password (never use reg_no as password!)
        generated_pw = None
        if not password:
            generated_pw = secrets.token_urlsafe(10) + "A1!"
            password = generated_pw
        try:
            validate_password(password)
        except DjangoValidationError as exc:
            return Response({"detail": " ".join(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)

        user = User.objects.create_user(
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
            FacultyPermission.objects.create(faculty=user)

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
        user = User.objects.filter(id=user_id).first()
        if not user:
            return Response({"detail": "User not found."}, status=status.HTTP_404_NOT_FOUND)
        for field in ("full_name", "department", "email", "registration_number"):
            if field in request.data:
                setattr(user, field, str(request.data[field]).strip())
        if "is_active" in request.data:
            user.is_active = bool(request.data["is_active"])
        if "is_suspended" in request.data:
            user.is_suspended = bool(request.data["is_suspended"])
        if "role" in request.data and request.data["role"] in (UserRole.STUDENT, UserRole.FACULTY, UserRole.ADMIN):
            user.role = request.data["role"]
            if user.role == UserRole.FACULTY:
                FacultyPermission.objects.get_or_create(faculty=user)
        user.save()
        record_audit(
            action="user_updated",
            request=request,
            target_type="User",
            target_id=str(user.id),
            details={"is_active": user.is_active, "is_suspended": user.is_suspended, "role": user.role},
        )
        return Response({"user": _serialize_user(user)})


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
        )
        for bf in bool_fields:
            if bf in request.data:
                setattr(fp, bf, bool(request.data[bf]))
        if "allowed_certificate_type_ids" in request.data and isinstance(request.data["allowed_certificate_type_ids"], list):
            fp.allowed_certificate_type_ids = [str(x) for x in request.data["allowed_certificate_type_ids"]]
        if "allowed_event_ids" in request.data and isinstance(request.data["allowed_event_ids"], list):
            fp.allowed_event_ids = [str(x) for x in request.data["allowed_event_ids"]]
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

    def post(self, request):
        pw = str(request.data.get("password", ""))
        totp_code = str(request.data.get("totp_code", "")).strip()
        if not request.user.check_password(pw):
            record_audit(action="reauth_failed", request=request, actor=request.user, success=False)
            return Response({"detail": "Invalid password."}, status=status.HTTP_401_UNAUTHORIZED)
        if request.user.mfa_enabled:
            secret = decrypt_text(request.user.mfa_secret_enc, f"mfa:{request.user.id}")
            if not totp_code or not pyotp.TOTP(secret).verify(totp_code, valid_window=1):
                record_audit(action="reauth_mfa_failed", request=request, actor=request.user, success=False)
                return Response({"detail": "Valid MFA code required."}, status=status.HTTP_401_UNAUTHORIZED)
        request.session["reauth_at"] = timezone.now().timestamp()
        record_audit(action="reauth_succeeded", request=request, actor=request.user)
        return Response({"reauthenticated": True})


class MfaBackupCodesView(APIView):
    """Generate 8 single-use Argon2-hashed TOTP recovery codes for Faculty/Admin."""

    permission_classes = [IsActivePortalUser]

    def post(self, request):
        if request.user.role not in (UserRole.FACULTY, UserRole.ADMIN):
            return Response({"detail": "Available for Faculty and Admin only."}, status=status.HTTP_403_FORBIDDEN)
        TOTPBackupCode.objects.filter(user=request.user, used_at__isnull=True).delete()
        plain_codes = [f"{secrets.token_hex(2).upper()}-{secrets.token_hex(2).upper()}" for _ in range(8)]
        for c in plain_codes:
            TOTPBackupCode.objects.create(user=request.user, code_hash=make_password(c))
        record_audit(action="mfa_backup_codes_generated", request=request, actor=request.user)
        return Response({"backup_codes": plain_codes})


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
