"""Security headers, CSP, session revocation, and configurable Admin CIDR isolation middleware."""

from __future__ import annotations

from importlib import import_module
import ipaddress
import time
from urllib.parse import parse_qs, urlparse

from django.conf import settings
from django.contrib.auth import logout
from django.contrib.sessions.backends.base import UpdateError
from django.contrib.sessions.exceptions import SessionInterrupted
from django.contrib.sessions.middleware import SessionMiddleware
from django.http import JsonResponse
from django.utils.cache import patch_vary_headers
from django.utils.http import http_date

from apps.accounts.models import UserSession
from apps.audit.services import get_client_ip


_PORTAL_SESSION_COOKIES = {
    "STUDENT": "cms_sid_student",
    "FACULTY": "cms_sid_faculty",
    "ADMIN": "cms_sid_admin",
}


def resolve_session_cookie_name(request) -> str:
    """Resolve portal-isolated session cookie name so Student/Faculty/Admin tabs never clobber one another."""
    portal = resolve_portal_from_request(request)
    if not portal:
        hdr_portal = str(request.META.get("HTTP_X_CMS_PORTAL") or "").strip().upper()
        if hdr_portal in _PORTAL_SESSION_COOKIES:
            portal = hdr_portal
    if not portal and request.method in ("GET", "HEAD"):
        q_portal = str(request.GET.get("_portal") or "").strip().upper()
        if q_portal in _PORTAL_SESSION_COOKIES:
            portal = q_portal
    if not portal:
        referer = str(request.META.get("HTTP_REFERER") or "")
        if referer:
            try:
                parsed = urlparse(referer)
                ref_path = parsed.path.lower()
                if ref_path.startswith("/admin"):
                    portal = "ADMIN"
                elif ref_path.startswith("/faculty"):
                    portal = "FACULTY"
                elif ref_path.startswith("/student"):
                    portal = "STUDENT"
                else:
                    ref_p = (parse_qs(parsed.query).get("portal") or [""])[0].strip().upper()
                    if ref_p in _PORTAL_SESSION_COOKIES:
                        portal = ref_p
            except Exception:
                pass
    return _PORTAL_SESSION_COOKIES.get(portal or "", settings.SESSION_COOKIE_NAME)


class PortalSessionMiddleware(SessionMiddleware):
    """Drop-in SessionMiddleware with per-portal session cookie isolation on shared hosts."""

    def __init__(self, get_response):
        super().__init__(get_response)
        engine = import_module(settings.SESSION_ENGINE)
        self.SessionStore = engine.SessionStore

    def process_request(self, request):
        cookie_name = resolve_session_cookie_name(request)
        request._cms_session_cookie_name = cookie_name
        session_key = request.COOKIES.get(cookie_name)
        request.session = self.SessionStore(session_key)

    def process_response(self, request, response):
        try:
            accessed = request.session.accessed
            modified = request.session.modified
            empty = request.session.is_empty()
        except AttributeError:
            return response

        cookie_name = getattr(request, "_cms_session_cookie_name", None) or resolve_session_cookie_name(request)

        if cookie_name in request.COOKIES and empty:
            response.delete_cookie(
                cookie_name,
                path=settings.SESSION_COOKIE_PATH,
                domain=settings.SESSION_COOKIE_DOMAIN,
                samesite=settings.SESSION_COOKIE_SAMESITE,
            )
            need_vary_cookie = True
        else:
            need_vary_cookie = accessed
            if (modified or settings.SESSION_SAVE_EVERY_REQUEST) and not empty:
                if request.session.get_expire_at_browser_close():
                    max_age = None
                    expires = None
                else:
                    max_age = request.session.get_expiry_age()
                    expires_time = time.time() + max_age
                    expires = http_date(expires_time)
                if response.status_code < 500:
                    try:
                        request.session.save()
                    except UpdateError:
                        raise SessionInterrupted(
                            "The request's session was deleted before the "
                            "request completed. The user may have logged "
                            "out in a concurrent request, for example."
                        )
                    response.set_cookie(
                        cookie_name,
                        request.session.session_key,
                        max_age=max_age,
                        expires=expires,
                        domain=settings.SESSION_COOKIE_DOMAIN,
                        path=settings.SESSION_COOKIE_PATH,
                        secure=settings.SESSION_COOKIE_SECURE or None,
                        httponly=settings.SESSION_COOKIE_HTTPONLY or None,
                        samesite=settings.SESSION_COOKIE_SAMESITE,
                    )
                    need_vary_cookie = True
        if need_vary_cookie:
            patch_vary_headers(response, ("Cookie",))
        return response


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
