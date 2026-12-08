"""Server-side RBAC and granular faculty permission enforcement."""

from __future__ import annotations

from rest_framework.permissions import BasePermission

from apps.accounts.models import FacultyPermission, UserRole


def faculty_has_perm(
    user,
    perm_name: str,
    cert_type_id: str | None = None,
    event_id: str | None = None,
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
