"""Security headers, CSP, session revocation, and configurable Admin CIDR isolation middleware."""

from __future__ import annotations

import ipaddress

from django.conf import settings
from django.contrib.auth import logout
from django.http import JsonResponse

from apps.accounts.models import UserSession
from apps.audit.services import get_client_ip


def resolve_portal_from_request(request) -> str | None:
    """Resolve the intended portal ('STUDENT', 'FACULTY', 'ADMIN') from the request host."""
    try:
        host = request.get_host().split(":")[0].strip().lower()
    except Exception:
        return None
    stu_host = getattr(settings, "STUDENT_PORTAL_HOST", "").lower()
    fac_host = getattr(settings, "FACULTY_PORTAL_HOST", "").lower()
    adm_host = getattr(settings, "ADMIN_PORTAL_HOST", "").lower()

    if host and (host == stu_host or host.startswith("student.")):
        return "STUDENT"
    if host and (host == fac_host or host.startswith("faculty.")):
        return "FACULTY"
    if host and (host == adm_host or host.startswith("admin.")):
        return "ADMIN"
    return None


def _ip_in_allowed_cidrs(ip_str: str | None, cidrs: list[str]) -> bool:
    if not cidrs:
        return True
    if not ip_str:
        return False
    try:
        ip_obj = ipaddress.ip_address(ip_str)
        for cidr in cidrs:
            if ip_obj in ipaddress.ip_network(cidr, strict=False):
                return True
    except ValueError:
        return False
    return False


class SecurityHeadersAndSessionMiddleware:
    """Applies strict HTTP security headers, session revocation, and optional Admin CIDR isolation."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # Optional WireGuard / internal CIDR restriction for /api/admin/
        admin_cidrs = getattr(settings, "ADMIN_ALLOWED_CIDRS", [])
        if admin_cidrs and request.path.startswith("/api/admin/"):
            client_ip = get_client_ip(request)
            if not _ip_in_allowed_cidrs(client_ip, admin_cidrs):
                return JsonResponse(
                    {"detail": "Administrator endpoint restricted to approved private network."},
                    status=403,
                )

        user = getattr(request, "user", None)
        if user and getattr(user, "is_authenticated", False):
            if not user.is_active or getattr(user, "is_suspended", False) or getattr(user, "is_deleted", False):
                logout(request)
            else:
                skey = getattr(request.session, "session_key", None)
                if skey and UserSession.objects.filter(session_key=skey, is_revoked=True).exists():
                    logout(request)

        # Separate Portal Host & Role Isolation (defense-in-depth alongside endpoint RBAC)
        host_portal = resolve_portal_from_request(request)
        if host_portal and request.path.startswith("/api/"):
            exempt = request.path in ("/api/health/", "/api/auth/csrf/", "/api/auth/logout/", "/api/portal/context/")
            if host_portal == "STUDENT" and (
                request.path.startswith("/api/faculty/") or request.path.startswith("/api/admin/")
            ):
                return JsonResponse({"detail": "Access denied on Student Portal."}, status=403)
            if host_portal == "FACULTY" and request.path.startswith("/api/admin/"):
                return JsonResponse({"detail": "Access denied on Faculty Portal."}, status=403)
            if not exempt and user and getattr(user, "is_authenticated", False) and user.role != host_portal:
                role_names = {"STUDENT": "Student", "FACULTY": "Faculty", "ADMIN": "Administrator"}
                return JsonResponse(
                    {
                        "detail": (
                            f"Access denied: {role_names.get(user.role, 'this account')} "
                            f"cannot access the {role_names.get(host_portal, 'requested')} portal."
                        )
                    },
                    status=403,
                )

        response = self.get_response(request)
        response["X-Content-Type-Options"] = "nosniff"
        response["X-Frame-Options"] = "DENY"
        response["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self'; "
            "style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob:; "
            "font-src 'self' data:; "
            "connect-src 'self'; "
            "frame-ancestors 'none'; "
            "base-uri 'self';"
        )
        if request.path.startswith("/api/"):
            response["Cache-Control"] = "no-store, no-cache, must-revalidate, private"
            response["Pragma"] = "no-cache"
        return response
