"""Server-side RBAC and granular faculty permission enforcement."""

from __future__ import annotations

import ipaddress
import os

from django.db.models import Max
from rest_framework.permissions import BasePermission

from apps.accounts.models import FacultyPermission, UserRole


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
        return bool(u and u.is_authenticated and u.can_authenticate_portal())


class IsAdminRole(BasePermission):
    def has_permission(self, request, view) -> bool:
        u = request.user
        return bool(u and u.is_authenticated and u.can_authenticate_portal() and u.role == UserRole.ADMIN)


class IsStudentRole(BasePermission):
    def has_permission(self, request, view) -> bool:
        u = request.user
        return bool(u and u.is_authenticated and u.can_authenticate_portal() and u.role == UserRole.STUDENT)


class IsFacultyOrAdmin(BasePermission):
    def has_permission(self, request, view) -> bool:
        u = request.user
        return bool(
            u
            and u.is_authenticated
            and u.can_authenticate_portal()
            and u.role in (UserRole.FACULTY, UserRole.ADMIN)
        )


class IsPrivateLanAdmin(BasePermission):
    """Restrict infrastructure telemetry/ops endpoints to Admins on private LAN/VPN CIDRs (never public tunnel)."""

    _DEFAULT_PRIVATE_CIDRS = ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "::1/128", "fc00::/7")

    def has_permission(self, request, view) -> bool:
        u = request.user
        if not (u and u.is_authenticated and u.can_authenticate_portal() and u.role == UserRole.ADMIN):
            return False

        # If request arrived through Cloudflare Tunnel from public internet, check real visitor IP
        cf_ip = request.META.get("HTTP_CF_CONNECTING_IP", "").strip()
        if cf_ip:
            client_ip = cf_ip
        else:
            from apps.audit.services import get_client_ip

            client_ip = get_client_ip(request) or ""

        if not client_ip:
            return False
        extra = [c.strip() for c in os.environ.get("OPS_ALLOWED_CIDRS", "").split(",") if c.strip()]
        cidrs = [*self._DEFAULT_PRIVATE_CIDRS, *extra]
        try:
            ip_obj = ipaddress.ip_address(client_ip)
            return any(ip_obj in ipaddress.ip_network(c, strict=False) for c in cidrs)
        except ValueError:
            return False
