"""Tests for Separate Student, Faculty, and Administrator Portals and Cross-Portal Isolation."""

from __future__ import annotations

import pyotp
import pytest
from django.conf import settings
from rest_framework.test import APIClient

from apps.accounts.crypto_utils import encrypt_text
from apps.accounts.models import FacultyPermission, User, UserRole
from apps.masterdata.models import StudentMasterRecord


@pytest.mark.django_db
def test_separate_portal_hosts_and_cross_portal_isolation() -> None:
    assert settings.SESSION_COOKIE_DOMAIN is None
    assert settings.CSRF_COOKIE_DOMAIN is None

    admin_secret = pyotp.random_base32()
    admin = User.objects.create_user(
        username="adm_p", password="Password123!", role=UserRole.ADMIN, is_active=True, mfa_enabled=True
    )
    admin.mfa_secret_enc = encrypt_text(admin_secret, f"mfa:{admin.id}")
    admin.save()

    fac = User.objects.create_user(username="fac_p", password="Password123!", role=UserRole.FACULTY, is_active=True)
    FacultyPermission.objects.create(faculty=fac, can_view_requests=True)

    StudentMasterRecord.objects.create(
        registration_number="26001", full_name="Portal Student", department="CSE", email="stu26001@kare.edu"
    )

    stu_host = {"HTTP_HOST": settings.STUDENT_PORTAL_HOST}
    fac_host = {"HTTP_HOST": settings.FACULTY_PORTAL_HOST}
    adm_host = {"HTTP_HOST": settings.ADMIN_PORTAL_HOST}

    anon = APIClient()
    # 1. Portal context detection by hostname without leaking Admin links to Student/default callers
    stu_ctx = anon.get("/api/portal/context/", **stu_host).json()
    assert stu_ctx["portal"] == "STUDENT"
    assert list(stu_ctx["portals"].keys()) == ["student"]
    assert "admin" not in stu_ctx["portals"]

    default_ctx = anon.get("/api/portal/context/").json()
    assert "admin" not in default_ctx["portals"]

    fac_ctx = anon.get("/api/portal/context/", **fac_host).json()
    assert fac_ctx["portal"] == "FACULTY"
    assert list(fac_ctx["portals"].keys()) == ["faculty"]
    assert "admin" not in fac_ctx["portals"]

    adm_ctx = anon.get("/api/portal/context/", **adm_host).json()
    assert adm_ctx["portal"] == "ADMIN"
    assert "admin" in adm_ctx["portals"]

    # 2. Student login allowed ONLY on student.yourdomain.com
    assert anon.post("/api/auth/student/initiate/", {"register_number": "26001", "full_name": "Portal Student"}, format="json", **fac_host).status_code == 403
    assert anon.post("/api/auth/student/initiate/", {"register_number": "26001", "full_name": "Portal Student"}, format="json", **adm_host).status_code == 403

    stu_client = APIClient()
    # Reg number + name alone blocked (401)
    assert stu_client.post(
        "/api/auth/student/initiate/",
        {"register_number": "26001", "full_name": "Portal Student"},
        format="json",
        **stu_host,
    ).status_code == 401
    init = stu_client.post(
        "/api/auth/student/initiate/",
        {
            "register_number": "26001",
            "full_name": "Portal Student",
            "verification_email": "stu26001@kare.edu",
            "passcode": "MySecPass99",
        },
        format="json",
        **stu_host,
    )
    assert init.status_code == 200
    assert init.json()["user"]["role"] == "STUDENT"

    # Student cannot access faculty or admin endpoints or cross-portal hosts
    assert stu_client.get("/api/faculty/requests/", **stu_host).status_code == 403
    assert stu_client.get("/api/admin/users/", **stu_host).status_code == 403
    assert stu_client.get("/api/auth/me/", **fac_host).status_code == 403
    assert stu_client.get("/api/auth/me/", **adm_host).status_code == 403
    assert stu_client.post("/api/auth/logout/", **stu_host).status_code == 200

    # 3. Faculty login allowed ONLY on faculty.yourdomain.com
    fac_client = APIClient()
    assert fac_client.post("/api/auth/login/", {"identifier": "fac_p", "password": "Password123!"}, format="json", **adm_host).status_code == 403
    assert fac_client.post("/api/auth/login/", {"identifier": "fac_p", "password": "Password123!"}, format="json", **stu_host).status_code == 403
    assert fac_client.post("/api/auth/login/", {"identifier": "fac_p", "password": "Password123!"}, format="json", **fac_host).status_code == 200
    assert fac_client.get("/api/faculty/requests/", **fac_host).status_code == 200
    assert fac_client.get("/api/admin/users/", **fac_host).status_code == 403
    assert fac_client.get("/api/auth/me/", **adm_host).status_code == 403
    assert fac_client.post("/api/auth/logout/", **fac_host).status_code == 200

    # 4. Admin login (with MFA) allowed ONLY on admin.yourdomain.com
    adm_client = APIClient()
    totp = pyotp.TOTP(admin_secret).now()
    assert adm_client.post("/api/auth/login/", {"identifier": "adm_p", "password": "Password123!", "totp_code": totp}, format="json", **fac_host).status_code == 403
    assert adm_client.post("/api/auth/login/", {"identifier": "adm_p", "password": "Password123!", "totp_code": totp}, format="json", **adm_host).status_code == 200
    assert adm_client.get("/api/admin/users/", **adm_host).status_code == 200
    assert adm_client.get("/api/auth/me/", **stu_host).status_code == 403
    assert adm_client.post("/api/auth/logout/", **adm_host).status_code == 200
