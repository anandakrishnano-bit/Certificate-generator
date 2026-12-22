"""Tests for Administrator Certificate Approval and Issuance Authority."""

from __future__ import annotations

import pymupdf as fitz
import pytest
from rest_framework.test import APIClient

from apps.accounts.models import FacultyPermission, User, UserRole
from apps.certificates.models import CertificateRequest, CertificateTemplate, CertificateType, RequestStatus
from apps.certificates.pdf_service import inspect_and_store_template
from apps.masterdata.models import StudentMasterRecord
from tests.helpers import create_mfa_admin


def _create_sample_template_pdf() -> bytes:
    doc = fitz.open()
    page = doc.new_page(width=595, height=420)
    page.insert_text((72, 100), "Certificate of Completion", fontsize=18)
    page.insert_text((72, 150), "Awarded to: {{STUDENT_NAME}}", fontsize=12)
    page.insert_text((72, 180), "Register Number: {{REGISTER_NUMBER}}", fontsize=12)
    page.insert_text((72, 210), "Certificate No: {{CERTIFICATE_NUMBER}}", fontsize=12)
    return doc.tobytes()


@pytest.mark.django_db
def test_admin_approval_workflow_issuance_revocation_and_guards() -> None:
    admin, _ = create_mfa_admin(username="adm_auth", password="Password123!", full_name="Chief Admin")
    fac = User.objects.create_user(username="fac_auth", password="Password123!", role=UserRole.FACULTY, full_name="Dr. Faculty", is_active=True)
    FacultyPermission.objects.create(faculty=fac, can_view_requests=True, can_approve=True, can_reject=True, can_generate_certificates=True)

    stu1 = User.objects.create_user(username="25001", password="Password123!", role=UserRole.STUDENT, registration_number="25001", full_name="Student One", department="CSE", is_active=True)
    stu2 = User.objects.create_user(username="25002", password="Password123!", role=UserRole.STUDENT, registration_number="25002", full_name="Student Two", department="CSE", is_active=True)
    stu3 = User.objects.create_user(username="25003", password="Password123!", role=UserRole.STUDENT, registration_number="25003", full_name="Student Three", department="CSE", is_active=True)
    for reg, nm in [("25001", "Student One"), ("25002", "Student Two"), ("25003", "Student Three")]:
        StudentMasterRecord.objects.create(registration_number=reg, full_name=nm, department="CSE")

    tpl = inspect_and_store_template(_create_sample_template_pdf(), "cert_tpl.pdf", "Sample Template", admin)

    # Certificate Type 1: Both Faculty & Admin approval required, direct admin approval disabled, faculty cannot generate
    ct_strict = CertificateType.objects.create(
        name="Strict Bonafide",
        category="Academic",
        template=tpl,
        require_faculty_approval=True,
        require_admin_approval=True,
        allow_direct_admin_approval=False,
        faculty_can_generate=False,
    )
    # Certificate Type 2: Direct admin approval permitted
    ct_direct = CertificateType.objects.create(
        name="Direct Admin Cert",
        category="Academic",
        template=tpl,
        require_faculty_approval=True,
        require_admin_approval=True,
        allow_direct_admin_approval=True,
        faculty_can_generate=True,
    )
    # Certificate Type 3: Admin approval disabled
    ct_fac_only = CertificateType.objects.create(
        name="Faculty Only Cert",
        category="Academic",
        template=tpl,
        require_faculty_approval=True,
        require_admin_approval=False,
        faculty_can_generate=True,
    )

    adm_client = APIClient()
    adm_client.force_authenticate(user=admin)
    fac_client = APIClient()
    fac_client.force_authenticate(user=fac)
    stu_client = APIClient()
    stu_client.force_authenticate(user=stu1)

    req1 = CertificateRequest.objects.create(reference_number="REQ-ADM-1", student=stu1, certificate_type=ct_strict)
    req2 = CertificateRequest.objects.create(reference_number="REQ-ADM-2", student=stu2, certificate_type=ct_strict)
    req3 = CertificateRequest.objects.create(reference_number="REQ-ADM-3", student=stu3, certificate_type=ct_direct)
    req4 = CertificateRequest.objects.create(reference_number="REQ-ADM-4", student=stu1, certificate_type=ct_fac_only)

    # 1. Direct admin approval blocked when allow_direct_admin_approval=False and faculty hasn't approved
    bad_direct = adm_client.post(f"/api/admin/certificate-requests/{req1.id}/decision/", {"decision": "approve"}, format="json")
    assert bad_direct.status_code == 400

    # 2. Faculty approves req1 -> moves to PENDING_ADMIN_APPROVAL
    f_app = fac_client.post(f"/api/faculty/requests/{req1.id}/decision/", {"decision": "approve", "comments": "Verified"}, format="json")
    assert f_app.status_code == 200
    assert f_app.json()["request"]["status"] == RequestStatus.PENDING_ADMIN_APPROVAL

    # 3. Unauthorised faculty generation attempt blocked (both faculty_can_generate=False & pending admin approval)
    f_gen_bad = fac_client.post(f"/api/faculty/requests/{req1.id}/generate/")
    assert f_gen_bad.status_code == 403

    # 4. Admin approves req1 -> moves to ADMIN_APPROVED
    a_app = adm_client.post(f"/api/admin/certificate-requests/{req1.id}/decision/", {"decision": "approve", "comments": "Cleared"}, format="json")
    assert a_app.status_code == 200
    assert a_app.json()["request"]["status"] == RequestStatus.ADMIN_APPROVED
    assert len(a_app.json()["request"]["approval_history_json"]) == 2

    # 5. Individual certificate generation by Admin -> ISSUED
    a_gen = adm_client.post(f"/api/admin/certificate-requests/{req1.id}/generate/")
    assert a_gen.status_code == 200
    cert_info = a_gen.json()["request"]["issued_certificate"]
    assert cert_info is not None
    assert a_gen.json()["request"]["status"] == RequestStatus.ISSUED

    # 6. Duplicate generation blocked (409 Conflict)
    dup_gen = adm_client.post(f"/api/admin/certificate-requests/{req1.id}/generate/")
    assert dup_gen.status_code == 409

    # 7. Student self-download is DISABLED by default after generation -> 403 until enabled
    assert cert_info["student_download_enabled"] is False
    dl_blocked = stu_client.get(f"/api/certificates/{cert_info['id']}/download/")
    assert dl_blocked.status_code == 403
    assert dl_blocked.json()["code"] == "download_disabled"

    # Authorized admin enables student download -> student downloads 200 OK
    en_resp = adm_client.post(f"/api/certificates/{cert_info['id']}/download-permission/", {"enabled": True}, format="json")
    assert en_resp.status_code == 200
    assert en_resp.json()["request"]["issued_certificate"]["student_download_enabled"] is True
    dl_ok = stu_client.get(f"/api/certificates/{cert_info['id']}/download/")
    assert dl_ok.status_code == 200

    # 8. Admin revokes certificate -> student download blocked (403)
    rev = adm_client.post(f"/api/admin/certificates/{cert_info['id']}/revoke/", {"reason": "Data correction"}, format="json")
    assert rev.status_code == 200
    assert rev.json()["request"]["status"] == RequestStatus.REVOKED
    dl_rev = stu_client.get(f"/api/certificates/{cert_info['id']}/download/")
    assert dl_rev.status_code == 403

    # 9. Faculty rejection & Admin rejection
    f_rej = fac_client.post(f"/api/faculty/requests/{req2.id}/decision/", {"decision": "reject", "rejection_reason": "Incomplete"}, format="json")
    assert f_rej.status_code == 200 and f_rej.json()["request"]["status"] == RequestStatus.REJECTED

    # 10. Direct admin approval when enabled + Batch generation
    d_app = adm_client.post(f"/api/admin/certificate-requests/{req3.id}/decision/", {"decision": "approve"}, format="json")
    assert d_app.status_code == 200 and d_app.json()["request"]["status"] == RequestStatus.ADMIN_APPROVED
    batch_gen = adm_client.post("/api/admin/certificate-requests/batch-generate/", {"request_ids": [str(req3.id)]}, format="json")
    assert batch_gen.status_code == 200
    assert len(batch_gen.json()["succeeded"]) == 1

    # 11. Admin approval disabled for ct_fac_only -> faculty approves directly to APPROVED and generates
    fo_app = fac_client.post(f"/api/faculty/requests/{req4.id}/decision/", {"decision": "approve"}, format="json")
    assert fo_app.status_code == 200 and fo_app.json()["request"]["status"] == RequestStatus.APPROVED
    fo_gen = fac_client.post(f"/api/faculty/requests/{req4.id}/generate/")
    assert fo_gen.status_code == 200 and fo_gen.json()["request"]["status"] == RequestStatus.ISSUED


@pytest.mark.django_db
def test_admin_creates_faculty_with_generation_permissions_and_faculty_issues_pdf() -> None:
    admin, _ = create_mfa_admin(username="adm_fac_gen", password="StrongAdm!2026")
    adm_client = APIClient()
    adm_client.force_authenticate(user=admin)

    # Reject malformed faculty_permissions payload cleanly (strict bool validation)
    bad_create = adm_client.post(
        "/api/admin/users/",
        {
            "username": "FAC_BAD_BOOL",
            "registration_number": "FAC_BAD_BOOL",
            "role": "FACULTY",
            "full_name": "Bad Flag Fac",
            "faculty_permissions": {"can_generate_certificates": "not_a_bool"},
        },
        format="json",
    )
    assert bad_create.status_code == 400

    # Create Faculty with initial approval + PDF generation permissions enabled
    ok_create = adm_client.post(
        "/api/admin/users/",
        {
            "username": "FAC_GEN_OK",
            "registration_number": "FAC_GEN_OK",
            "role": "FACULTY",
            "full_name": "Prof PDF Generator",
            "department": "CSE",
            "password": "FacGenPass!2026",
            "faculty_permissions": {
                "can_view_requests": True,
                "can_approve": True,
                "can_reject": True,
                "can_generate_certificates": True,
            },
        },
        format="json",
    )
    assert ok_create.status_code == 201
    fac_data = ok_create.json()["user"]
    assert fac_data["faculty_permissions"]["can_generate_certificates"] is True
    assert fac_data["faculty_permissions"]["can_approve"] is True

    stu = User.objects.create_user(
        username="25999",
        password="Password123!",
        role=UserRole.STUDENT,
        registration_number="25999",
        full_name="Student Cert Target",
        department="CSE",
        is_active=True,
    )
    StudentMasterRecord.objects.create(
        registration_number="25999",
        full_name="Student Cert Target",
        department="CSE",
        is_valid=True,
    )
    tpl = inspect_and_store_template(_create_sample_template_pdf(), "FacGenTpl.pdf", "FacGenTpl", admin)
    ct = CertificateType.objects.create(
        name="Fac Gen Completion",
        template=tpl,
        require_faculty_approval=True,
        require_admin_approval=False,
        faculty_can_generate=True,
    )
    req_obj = CertificateRequest.objects.create(reference_number="REQ-FG-25999", student=stu, certificate_type=ct)

    fac_user = User.objects.get(username="FAC_GEN_OK")
    fac_client = APIClient()
    fac_client.force_authenticate(user=fac_user)
    app = fac_client.post(f"/api/faculty/requests/{req_obj.id}/decision/", {"decision": "approve"}, format="json")
    assert app.status_code == 200
    assert app.json()["request"]["status"] == RequestStatus.APPROVED

    gen = fac_client.post(f"/api/faculty/requests/{req_obj.id}/generate/")
    assert gen.status_code == 200
    assert gen.json()["request"]["status"] == RequestStatus.ISSUED
    cert_id = gen.json()["request"]["issued_certificate"]["id"]

    pdf_resp = fac_client.get(f"/api/certificates/{cert_id}/download/")
    assert pdf_resp.status_code == 200
    pdf_bytes = b"".join(pdf_resp.streaming_content) if getattr(pdf_resp, "streaming", False) else pdf_resp.content
    assert pdf_bytes.startswith(b"%PDF-")
