"""Server-side RBAC and granular faculty permission enforcement."""

from __future__ import annotations

import ipaddress
import os

from rest_framework import status
from rest_framework.exceptions import APIException
from rest_framework.permissions import BasePermission

from apps.accounts.models import FacultyPermission, TOTPBackupCode, UserRole


class PortalSecurityGateException(APIException):
    """Structured 403 error preserving native boolean flags for forced password/MFA gates."""

    status_code = status.HTTP_403_FORBIDDEN
    default_code = "security_gate_required"

    def __init__(self, payload: dict) -> None:
        self.payload = dict(payload)
        super().__init__(detail=self.payload.get("detail", "Security verification required."))


def validate_portal_security_state(request, view) -> None:
    """Enforce server-side password-change and mandatory Admin TOTP MFA across all protected views."""
    u = getattr(request, "user", None)
    if not u or not getattr(u, "is_authenticated", False) or not u.can_authenticate_portal():
        return

    if getattr(u, "must_change_password", False) and not getattr(view, "allow_pending_password_change", False):
        raise PortalSecurityGateException({
            "detail": "Password change required before accessing portal resources.",
            "code": "password_change_required",
            "password_change_required": True,
        })

    if u.role == UserRole.ADMIN and not getattr(view, "allow_pending_mfa_onboarding", False):
        has_totp_secret = bool(getattr(u, "mfa_secret_enc", ""))
        has_backup_code = TOTPBackupCode.objects.filter(user=u, used_at__isnull=True).exists()
        if not u.mfa_enabled or not (has_totp_secret or has_backup_code):
            raise PortalSecurityGateException({
                "detail": "Mandatory administrator TOTP MFA must be enabled before accessing administrative resources.",
                "code": "mfa_setup_required",
                "mfa_setup_required": True,
            })

        django_req = getattr(request, "_request", request)
        is_force_auth = getattr(django_req, "_force_auth_user", None) is not None
        session = getattr(request, "session", None)
        if not is_force_auth and (session is None or not session.get("mfa_verified", False)):
            raise PortalSecurityGateException({
                "detail": "Administrator session requires TOTP MFA verification.",
                "code": "mfa_verification_required",
                "mfa_verification_required": True,
            })


def faculty_has_perm(
    user,
    perm_name: str,
    cert_type_id: str | None = None,
    event_id: str | None = None,
    department: str | None = None,
) -> bool:
    """Verify strictly on the backend whether a user has the requested permission & scope."""
    if not user or not user.is_authenticated or not user.can_authenticate_portal():
        return False
    if user.role == UserRole.ADMIN:
        return True
    if user.role != UserRole.FACULTY:
        return False
    try:
        fp: FacultyPermission = user.faculty_permissions
    except FacultyPermission.DoesNotExist:
        return False
    if not getattr(fp, perm_name, False):
        return False
    if cert_type_id and fp.allowed_certificate_type_ids:
        if str(cert_type_id) not in [str(x) for x in fp.allowed_certificate_type_ids]:
            return False
    if event_id and fp.allowed_event_ids:
        if str(event_id) not in [str(x) for x in fp.allowed_event_ids]:
            return False
    if department is not None and fp.allowed_departments:
        allowed_lower = [str(d).strip().lower() for d in fp.allowed_departments if str(d).strip()]
        if allowed_lower and (department or "").strip().lower() not in allowed_lower:
            return False
    return True


class IsActivePortalUser(BasePermission):
    def has_permission(self, request, view) -> bool:
        u = request.user
        if not (u and u.is_authenticated and u.can_authenticate_portal()):
            return False
        validate_portal_security_state(request, view)
        return True


class IsAdminRole(BasePermission):
    def has_permission(self, request, view) -> bool:
        u = request.user
        if not (u and u.is_authenticated and u.can_authenticate_portal() and u.role == UserRole.ADMIN):
            return False
        validate_portal_security_state(request, view)
        return True


class IsStudentRole(BasePermission):
    def has_permission(self, request, view) -> bool:
        u = request.user
        if not (u and u.is_authenticated and u.can_authenticate_portal() and u.role == UserRole.STUDENT):
            return False
        validate_portal_security_state(request, view)
        return True


class IsFacultyOrAdmin(BasePermission):
    def has_permission(self, request, view) -> bool:
        u = request.user
        if not (
            u
            and u.is_authenticated
            and u.can_authenticate_portal()
            and u.role in (UserRole.FACULTY, UserRole.ADMIN)
        ):
            return False
        validate_portal_security_state(request, view)
        return True


class IsPrivateLanAdmin(BasePermission):
    """Restrict infrastructure telemetry/ops endpoints to Admins on private LAN/VPN CIDRs (never public tunnel)."""

    _DEFAULT_PRIVATE_CIDRS = ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "::1/128", "fc00::/7")

    def has_permission(self, request, view) -> bool:
        u = request.user
        if not (u and u.is_authenticated and u.can_authenticate_portal() and u.role == UserRole.ADMIN):
            return False
        validate_portal_security_state(request, view)

        from django.conf import settings

        remote_addr = str(request.META.get("REMOTE_ADDR", "")).strip()
        trusted_proxies = set(getattr(settings, "TRUSTED_PROXY_IPS", ["127.0.0.1", "::1"]))
        cf_ip = request.META.get("HTTP_CF_CONNECTING_IP", "").strip() if remote_addr in trusted_proxies else ""
        if cf_ip:
            client_ip = cf_ip
        else:
            from apps.audit.services import get_client_ip

            client_ip = get_client_ip(request) or ""

        if not client_ip:
            return False
        extra = [] if cf_ip else [c.strip() for c in os.environ.get("OPS_ALLOWED_CIDRS", "").split(",") if c.strip()]
        cidrs = [*self._DEFAULT_PRIVATE_CIDRS, *extra]
        try:
            ip_obj = ipaddress.ip_address(client_ip)
            return any(ip_obj in ipaddress.ip_network(c, strict=False) for c in cidrs)
        except ValueError:
            return False
