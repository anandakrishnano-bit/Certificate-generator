"""Regression tests for supporting attachment download RBAC/IDOR and template recovery."""

from __future__ import annotations

import pymupdf as fitz
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from apps.accounts.models import FacultyPermission, User, UserRole
from apps.accounts.storage_backend import private_storage
from apps.certificates.models import CertificateRequest, CertificateType
from apps.certificates.pdf_service import inspect_and_store_template
from tests.helpers import create_mfa_admin


def _sample_pdf() -> bytes:
    doc = fitz.open()
    page = doc.new_page(width=595, height=420)
    page.insert_text((72, 120), "Awarded to {{STUDENT_NAME}}", fontsize=14)
    return doc.tobytes()


@pytest.mark.django_db
def test_attachment_upload_download_rbac_and_template_recovery(settings, tmp_path) -> None:
    settings.PRIVATE_STORAGE_ROOT = tmp_path / "priv"
    admin, _ = create_mfa_admin(username="adm_att", password="Password123!")
    fac_ok = User.objects.create_user(username="fac_att_ok", password="Password123!", role=UserRole.FACULTY, is_active=True)
    FacultyPermission.objects.create(faculty=fac_ok, can_view_requests=True, can_manage_templates=True)
    fac_no = User.objects.create_user(username="fac_att_no", password="Password123!", role=UserRole.FACULTY, is_active=True)
    FacultyPermission.objects.create(faculty=fac_no, can_view_requests=False)

    stu1 = User.objects.create_user(username="27001", password="Password123!", role=UserRole.STUDENT, registration_number="27001", is_active=True)
    stu2 = User.objects.create_user(username="27002", password="Password123!", role=UserRole.STUDENT, registration_number="27002", is_active=True)

    ct = CertificateType.objects.create(name="Attachment Cert", category="Academic")
    req1 = CertificateRequest.objects.create(reference_number="REQ-ATT-1", student=stu1, certificate_type=ct)

    c_stu1 = APIClient()
    c_stu1.force_authenticate(user=stu1)
    up = c_stu1.post(
        f"/api/student/requests/{req1.id}/attachments/",
        {"file": SimpleUploadedFile("proof.pdf", b"%PDF-1.4\ntest", content_type="application/pdf")},
        format="multipart",
    )
    assert up.status_code == 201
    att_id = up.json()["id"]

    # Owner student, permitted faculty, and admin can download
    assert c_stu1.get(f"/api/attachments/{att_id}/download/").status_code == 200
    c_fac_ok = APIClient()
    c_fac_ok.force_authenticate(user=fac_ok)
    dl_fac = c_fac_ok.get(f"/api/attachments/{att_id}/download/")
    assert dl_fac.status_code == 200
    assert dl_fac["X-Content-Type-Options"] == "nosniff"

    # Other student (IDOR) and unpermitted faculty blocked (403)
    c_stu2 = APIClient()
    c_stu2.force_authenticate(user=stu2)
    assert c_stu2.get(f"/api/attachments/{att_id}/download/").status_code == 403

    c_fac_no = APIClient()
    c_fac_no.force_authenticate(user=fac_no)
    assert c_fac_no.get(f"/api/attachments/{att_id}/download/").status_code == 403

    # Template recovery: simulate missing template file after ephemeral container restart
    tpl = inspect_and_store_template(_sample_pdf(), "tpl.pdf", "Recovery Tpl", admin)
    missing_path = settings.PRIVATE_STORAGE_ROOT / "templates" / tpl.storage_name
    missing_path.unlink()

    c_adm = APIClient()
    c_adm.force_authenticate(user=admin)
    lst = c_adm.get("/api/admin/templates/").json()["results"]
    assert lst[0]["file_available"] is False

    prev_missing = c_adm.post(f"/api/admin/templates/{tpl.id}/preview/", {"values": {"STUDENT_NAME": "Test"}}, format="json")
    assert prev_missing.status_code == 404

    # Re-upload in place restores availability
    rep = c_adm.post(
        f"/api/admin/templates/{tpl.id}/",
        {"file": SimpleUploadedFile("tpl_new.pdf", _sample_pdf(), content_type="application/pdf")},
        format="multipart",
    )
    assert rep.status_code == 200
    assert rep.json()["file_available"] is True
    tpl.refresh_from_db()
    assert private_storage.exists(f"templates/{tpl.storage_name}")

    # Delete template
    assert c_adm.delete(f"/api/admin/templates/{tpl.id}/").status_code == 200
