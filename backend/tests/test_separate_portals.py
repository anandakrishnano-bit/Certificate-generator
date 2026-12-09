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

    stu_host = {"HTTP_HOST": "student.u-cert.yourdomain.com"}
    fac_host = {"HTTP_HOST": "faculty.u-cert.yourdomain.com"}
    adm_host = {"HTTP_HOST": "admin.u-cert.yourdomain.com"}

    anon = APIClient()
    # 1. Portal context detection by hostname
    assert anon.get("/api/portal/context/", **stu_host).json()["portal"] == "STUDENT"
    assert anon.get("/api/portal/context/", **fac_host).json()["portal"] == "FACULTY"
    assert anon.get("/api/portal/context/", **adm_host).json()["portal"] == "ADMIN"

    # 2. Student login allowed ONLY on student.yourdomain.com
    assert anon.post("/api/auth/student/initiate/", {"register_number": "26001", "full_name": "Portal Student"}, format="json", **fac_host).status_code == 403
    assert anon.post("/api/auth/student/initiate/", {"register_number": "26001", "full_name": "Portal Student"}, format="json", **adm_host).status_code == 403

    stu_client = APIClient()
    init = stu_client.post("/api/auth/student/initiate/", {"register_number": "26001", "full_name": "Portal Student"}, format="json", **stu_host)
    assert init.status_code == 200
    ver = stu_client.post(
        "/api/auth/student/verify/",
        {"challenge_id": init.json()["challenge_id"], "code": init.json()["dev_verification_code"]},
        format="json",
        **stu_host,
    )
    assert ver.status_code == 200
    assert ver.json()["user"]["role"] == "STUDENT"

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
