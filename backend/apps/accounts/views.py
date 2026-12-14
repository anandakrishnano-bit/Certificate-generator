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
from django.db import transaction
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
    StudentActivationCode,
    StudentLoginChallenge,
    TOTPBackupCode,
    User,
    UserRole,
    UserSession,
)
from apps.accounts.permissions import IsActivePortalUser, IsAdminRole
from apps.audit.models import AuditLog, Notification
from apps.audit.services import get_client_ip, record_audit
from apps.masterdata.connector_service import verify_student_via_official_source
from apps.masterdata.models import StudentMasterRecord
from django.contrib.auth.hashers import check_password, make_password


def has_recent_reauth(request, max_age_seconds: int = 300) -> bool:
    """Verify whether the current session completed explicit re-authentication recently."""
    ts = request.session.get("reauth_at")
    if not ts:
        return False
    return (timezone.now().timestamp() - float(ts)) <= max_age_seconds


def _serialize_user(u: User, master_rec: StudentMasterRecord | None = None) -> dict:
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

    return {
        "id": str(u.id),
        "username": u.username,
        "role": u.role,
        "registration_number": mrec.registration_number if (u.role == UserRole.STUDENT and mrec) else u.registration_number,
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
                with transaction.atomic():
                    locked_user = User.objects.select_for_update().filter(id=user_obj.id).first()
                    if locked_user is not None:
                        locked_user.failed_login_attempts += 1
                        if locked_user.failed_login_attempts >= getattr(settings, "LOGIN_MAX_FAILURES", 5):
                            lock_sec = getattr(settings, "LOGIN_LOCKOUT_SECONDS", 300)
                            locked_user.locked_until = timezone.now() + timedelta(seconds=lock_sec)
                        locked_user.save(update_fields=["failed_login_attempts", "locked_until"])
            LoginAttempt.objects.create(identifier=identifier, ip_address=ip, succeeded=False)
            record_audit(action="login_failed", request=request, actor_identifier=identifier, success=False)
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
                with transaction.atomic():
                    locked_user = User.objects.select_for_update().filter(id=auth_user.id).first()
                    if locked_user is not None:
                        locked_user.failed_login_attempts += 1
                        if locked_user.failed_login_attempts >= getattr(settings, "LOGIN_MAX_FAILURES", 5):
                            lock_sec = getattr(settings, "LOGIN_LOCKOUT_SECONDS", 300)
                            locked_user.locked_until = timezone.now() + timedelta(seconds=lock_sec)
                        locked_user.save(update_fields=["failed_login_attempts", "locked_until"])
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
        skey = getattr(request.session, "session_key", None)
        if skey:
            UserSession.objects.filter(session_key=skey).update(is_revoked=True)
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
        old_skey = getattr(request.session, "session_key", None)
        login(request, request.user)  # Rotate session after password change
        new_skey = getattr(request.session, "session_key", None)
        UserSession.objects.filter(user=request.user, is_revoked=False).exclude(session_key=new_skey or "").update(is_revoked=True)
        if new_skey and new_skey != old_skey:
            UserSession.objects.update_or_create(
                session_key=new_skey,
                defaults={
                    "user": request.user,
                    "ip_address": get_client_ip(request),
                    "user_agent": str(request.META.get("HTTP_USER_AGENT", ""))[:250],
                    "is_revoked": False,
                },
            )
        record_audit(action="password_changed", request=request, actor=request.user)
        return Response({"detail": "Password updated successfully."})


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

    def post(self, request):
        if request.user.role not in (UserRole.FACULTY, UserRole.ADMIN):
            return Response({"detail": "MFA setup is available for Faculty and Administrator accounts."}, status=status.HTTP_403_FORBIDDEN)
        secret = pyotp.random_base32()
        request.user.mfa_secret_enc = encrypt_text(secret, f"mfa:{request.user.id}")
        request.user.save(update_fields=["mfa_secret_enc"])
        uri = pyotp.TOTP(secret).provisioning_uri(
            name=request.user.email or request.user.username,
            issuer_name="U-CERT (University Certificate Management System)",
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
        include_deleted = request.query_params.get("include_deleted", "").lower() == "true"
        qs = User.objects.select_related("faculty_permissions").all().order_by("role", "registration_number", "username")
        if not include_deleted:
            qs = qs.filter(is_deleted=False)
        if role_filter in (UserRole.STUDENT, UserRole.FACULTY, UserRole.ADMIN):
            qs = qs.filter(role=role_filter)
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
        if user.id == request.user.id:
            if request.data.get("is_active") is False or request.data.get("is_suspended") is True:
                return Response({"detail": "You cannot deactivate or suspend your own administrator account."}, status=status.HTTP_400_BAD_REQUEST)
        if user.role == UserRole.ADMIN and (request.data.get("is_active") is False or request.data.get("is_suspended") is True):
            other_admins = User.objects.filter(role=UserRole.ADMIN, is_active=True, is_suspended=False, is_deleted=False).exclude(id=user.id).count()
            if other_admins == 0:
                return Response({"detail": "Cannot deactivate or suspend the last active administrator."}, status=status.HTTP_400_BAD_REQUEST)

        # Privilege / status changes require recent re-authentication
        if any(k in request.data for k in ("role", "is_active", "is_suspended")) and not has_recent_reauth(request):
            return Response({"detail": "Re-authentication required for privilege or account status changes.", "reauth_required": True}, status=status.HTTP_403_FORBIDDEN)

        for field in ("full_name", "department", "email", "registration_number", "mobile_number"):
            if field in request.data:
                if user.role == UserRole.STUDENT and field != "mobile_number":
                    return Response(
                        {"detail": "Student profile attributes come from Master Data only. Update the Master Workbook instead."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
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
        if not user.is_active or user.is_suspended:
            UserSession.objects.filter(user=user, is_revoked=False).update(is_revoked=True)
        record_audit(
            action="user_updated",
            request=request,
            target_type="User",
            target_id=str(user.id),
            details={"is_active": user.is_active, "is_suspended": user.is_suspended, "role": user.role},
        )
        return Response({"user": _serialize_user(user)})

    def delete(self, request, user_id):
        from apps.certificates.models import CertificateRequest, IssuedCertificate

        user = User.objects.filter(id=user_id).first()
        if not user:
            return Response({"detail": "User not found."}, status=status.HTTP_404_NOT_FOUND)
        if user.id == request.user.id:
            return Response({"detail": "You cannot delete your own currently logged-in administrator account."}, status=status.HTTP_400_BAD_REQUEST)
        if user.role == UserRole.ADMIN:
            other_admins = User.objects.filter(role=UserRole.ADMIN, is_active=True, is_suspended=False, is_deleted=False).exclude(id=user.id).count()
            if other_admins == 0:
                return Response({"detail": "Cannot delete the last active administrator account."}, status=status.HTTP_400_BAD_REQUEST)

        permanent = request.query_params.get("permanent", "").lower() == "true"
        has_history = (
            CertificateRequest.objects.filter(Q(student=user) | Q(reviewed_by=user)).exists()
            or IssuedCertificate.objects.filter(Q(student=user) | Q(issued_by=user)).exists()
        )

        if permanent:
            if has_history:
                return Response(
                    {"detail": "Account has historical certificate requests or issued certificates. Use soft delete to preserve institutional records."},
                    status=status.HTTP_409_CONFLICT,
                )
            username = user.username
            role = user.role
            user.delete()
            record_audit(
                action="user_permanently_deleted",
                request=request,
                target_type="User",
                target_id=str(user_id),
                details={"username": username, "role": role},
            )
            return Response({"detail": "Account permanently deleted.", "deletion_type": "permanent"})

        user.is_deleted = True
        user.is_active = False
        user.deleted_at = timezone.now()
        user.deleted_by = request.user
        user.save(update_fields=["is_deleted", "is_active", "deleted_at", "deleted_by"])
        UserSession.objects.filter(user=user, is_revoked=False).update(is_revoked=True)
        record_audit(
            action="user_soft_deleted",
            request=request,
            target_type="User",
            target_id=str(user.id),
            details={"username": user.username, "role": user.role, "has_history": has_history},
        )
        return Response({"detail": "Account deactivated and soft-deleted (historical audit records preserved).", "deletion_type": "soft", "user": _serialize_user(user)})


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


class AdminUserRestoreView(APIView):
    """Restore a soft-deleted account."""

    permission_classes = [IsAdminRole]

    def post(self, request, user_id):
        user = User.objects.filter(id=user_id, is_deleted=True).first()
        if not user:
            return Response({"detail": "Soft-deleted account not found."}, status=status.HTTP_404_NOT_FOUND)
        user.is_deleted = False
        user.is_active = True
        user.deleted_at = None
        user.deleted_by = None
        user.save(update_fields=["is_deleted", "is_active", "deleted_at", "deleted_by"])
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


class StudentLoginInitiateView(APIView):
    """Step 1 of password-free student login: verify Register Number + Full Name & issue OTP challenge."""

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
            # Uniform message prevents register-number enumeration
            return Response(
                {"detail": "Unable to verify student identity. Please check your register number and full name."},
                status=status.HTTP_401_UNAUTHORIZED,
            )

        # Direct student login using verified Register Number + Full Name (synced strictly from Master Data)
        user = User.objects.filter(
            registration_number__iexact=lookup["register_number"],
            role=UserRole.STUDENT,
        ).first()
        if user is None:
            user = User.objects.create(
                username=lookup["register_number"],
                role=UserRole.STUDENT,
                registration_number=lookup["register_number"],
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
                ("registration_number", lookup["register_number"]),
                ("full_name", lookup["full_name"]),
                ("department", lookup.get("department", "")),
                ("email", lookup.get("email", "")),
            ):
                if getattr(user, attr) != val:
                    setattr(user, attr, val)
                    changed_fields.append(attr)
            if changed_fields:
                user.save(update_fields=changed_fields)

        if not user.can_authenticate_portal():
            return Response({"detail": "Student account is deactivated or suspended."}, status=status.HTTP_403_FORBIDDEN)

        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        request.session["reauth_at"] = timezone.now().timestamp()
        if request.session.session_key:
            UserSession.objects.update_or_create(
                session_key=request.session.session_key,
                defaults={
                    "user": user,
                    "ip_address": ip,
                    "user_agent": str(request.META.get("HTTP_USER_AGENT", ""))[:250],
                    "is_revoked": False,
                },
            )
        LoginAttempt.objects.create(identifier=lookup["register_number"], ip_address=ip, succeeded=True)
        record_audit(action="student_login_succeeded", request=request, actor=user)
        return Response({"user": _serialize_user(user), "direct_login": True}, status=status.HTTP_200_OK)


class StudentLoginVerifyView(APIView):
    """Step 2 of password-free student login: verify 6-digit OTP or Admin activation code."""

    permission_classes = [AllowAny]

    def post(self, request):
        host_portal = resolve_portal_from_request(request)
        if host_portal in ("FACULTY", "ADMIN"):
            return Response({"detail": "Student login is only permitted on the Student Portal."}, status=status.HTTP_403_FORBIDDEN)
        challenge_id = str(request.data.get("challenge_id", "")).strip()
        code = str(request.data.get("code", "")).strip()
        ip = get_client_ip(request)

        if not challenge_id or not code:
            return Response({"detail": "Verification challenge and code are required."}, status=status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            challenge = StudentLoginChallenge.objects.select_for_update().filter(id=challenge_id).first()
            if not challenge or not challenge.is_valid():
                return Response({"detail": "Verification challenge is invalid or expired."}, status=status.HTTP_401_UNAUTHORIZED)

            verified = check_password(code, challenge.code_hash)
            if not verified:
                # Also check Admin-issued single-use activation code for this student
                act_codes = StudentActivationCode.objects.select_for_update().filter(
                    registration_number__iexact=challenge.registration_number,
                    used_at__isnull=True,
                    expires_at__gt=timezone.now(),
                )
                for ac in act_codes:
                    if check_password(code, ac.code_hash):
                        ac.used_at = timezone.now()
                        ac.save(update_fields=["used_at"])
                        verified = True
                        break

            if not verified:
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

        # Look up or provision operational Student User (without creating fake master records!)
        user = User.objects.filter(
            registration_number__iexact=challenge.registration_number,
            role=UserRole.STUDENT,
        ).first()
        if user is None:
            lookup = verify_student_via_official_source(challenge.registration_number, challenge.full_name)
            user = User.objects.create(
                username=challenge.registration_number,
                role=UserRole.STUDENT,
                registration_number=challenge.registration_number,
                full_name=challenge.full_name,
                department=lookup.get("department", ""),
                email=lookup.get("email", ""),
                is_active=True,
            )
            user.set_unusable_password()
            user.save()

        if not user.can_authenticate_portal():
            return Response({"detail": "Student account is deactivated or suspended."}, status=status.HTTP_403_FORBIDDEN)

        login(request, user, backend="django.contrib.auth.backends.ModelBackend")
        request.session["reauth_at"] = timezone.now().timestamp()
        if request.session.session_key:
            UserSession.objects.update_or_create(
                session_key=request.session.session_key,
                defaults={
                    "user": user,
                    "ip_address": ip,
                    "user_agent": str(request.META.get("HTTP_USER_AGENT", ""))[:250],
                    "is_revoked": False,
                },
            )
        LoginAttempt.objects.create(identifier=challenge.registration_number, ip_address=ip, succeeded=True)
        record_audit(action="student_login_succeeded", request=request, actor=user)
        return Response({"user": _serialize_user(user)})


class AdminStudentActivationCodeView(APIView):
    """Administrator issues a single-use activation code for a student's password-free verification."""

    permission_classes = [IsAdminRole]

    def post(self, request):
        reg_no = str(request.data.get("registration_number", "")).strip()
        if not reg_no:
            return Response({"detail": "Registration number is required."}, status=status.HTTP_400_BAD_REQUEST)
        code = f"{secrets.randbelow(900000) + 100000}"
        StudentActivationCode.objects.create(
            registration_number=reg_no,
            code_hash=make_password(code),
            issued_by=request.user,
            expires_at=timezone.now() + timedelta(hours=24),
        )
        record_audit(
            action="admin_issued_student_activation_code",
            request=request,
            details={"registration_number": reg_no},
        )
        return Response({"registration_number": reg_no, "activation_code": code, "expires_in_hours": 24})


class PortalContextView(APIView):
    """Return the active portal role and configured portal hostnames for the current request."""

    permission_classes = [AllowAny]

    def get(self, request):
        portal = resolve_portal_from_request(request)
        scheme = "https" if request.is_secure() else "http"
        return Response({
            "portal": portal,
            "host": request.get_host(),
            "portals": {
                "student": f"{scheme}://{getattr(settings, 'STUDENT_PORTAL_HOST', 'student.localhost')}",
                "faculty": f"{scheme}://{getattr(settings, 'FACULTY_PORTAL_HOST', 'faculty.localhost')}",
                "admin": f"{scheme}://{getattr(settings, 'ADMIN_PORTAL_HOST', 'admin.localhost')}",
            },
        })
