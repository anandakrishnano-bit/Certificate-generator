"""Regression tests for portal session cookie isolation and custom question-to-PDF placeholders."""

from __future__ import annotations

import pymupdf as fitz
import pyotp
import pytest
from django.test import override_settings
from rest_framework.test import APIClient

from apps.accounts.models import FacultyPermission, User, UserRole
from apps.certificates.models import CertificateType, IssuedCertificate
from apps.certificates.pdf_service import inspect_and_store_template, load_decrypted_certificate_pdf
from apps.masterdata.models import StudentMasterRecord
from tests.helpers import create_mfa_admin


def _create_custom_placeholder_template_pdf() -> bytes:
    doc = fitz.open()
    page = doc.new_page(width=792, height=612)
    page.insert_text((72, 90), "Institutional Internship Certificate", fontsize=20)
    page.insert_text((72, 160), "Student: {{STUDENT_NAME}}", fontsize=12)
    page.insert_text((72, 200), "Reg No: {{REGISTER_NUMBER}}", fontsize=12)
    page.insert_text((72, 240), "Duration (Days): {{INTERNSHIP_DAYS}}", fontsize=12)
    page.insert_text((72, 280), "Topic: {{PROJECT_TOPIC}}", fontsize=12)
    page.insert_text((72, 320), "Cert No: {{CERTIFICATE_NUMBER}}", fontsize=12)
    return doc.tobytes()


@pytest.mark.django_db
@override_settings(ADMIN_ALLOWED_CIDRS=[])
def test_portal_session_cookies_isolated_on_shared_origin() -> None:
    """Logging into or out of one portal on a shared host never overwrites or logs out other portals."""
    admin, secret = create_mfa_admin(username="adm_iso", password="StrongPassword!1", full_name="Admin Iso")
    fac = User.objects.create_user(
        username="FAC_ISO_01",
        password="FacultyPassword!1",
        role=UserRole.FACULTY,
        full_name="Prof Iso",
        department="CSE",
        is_active=True,
    )
    FacultyPermission.objects.create(faculty=fac, can_view_requests=True, can_approve=True)
    StudentMasterRecord.objects.create(
        registration_number="9925009001",
        full_name="Student Iso One",
        department="CSE",
        is_archived=False,
    )

    # Single shared browser cookie jar hitting one shared origin across all three portals
    browser = APIClient(enforce_csrf_checks=True)

    # Fetch CSRF cookie cleanly on Student Portal
    r_csrf = browser.get("/api/auth/csrf/", HTTP_X_CMS_PORTAL="STUDENT")
    assert r_csrf.status_code == 200
    assert "csrftoken" in browser.cookies

    # 1. Sign in to Admin Portal inside this shared browser
    r_adm_login = browser.post(
        "/api/auth/login/",
        {
            "identifier": "adm_iso",
            "password": "StrongPassword!1",
            "totp_code": pyotp.TOTP(secret).now(),
            "portal": "ADMIN",
        },
        format="json",
        HTTP_X_CMS_PORTAL="ADMIN",
        HTTP_X_CSRFTOKEN=browser.cookies["csrftoken"].value,
    )
    assert r_adm_login.status_code == 200, r_adm_login.json()
    assert "cms_sid_admin" in browser.cookies
    adm_sid = browser.cookies["cms_sid_admin"].value
    assert adm_sid

    # 2. Sign in to Faculty Portal inside the same browser (single cookie jar)
    r_fac_login = browser.post(
        "/api/auth/login/",
        {
            "identifier": "FAC_ISO_01",
            "password": "FacultyPassword!1",
            "portal": "FACULTY",
        },
        format="json",
        HTTP_X_CMS_PORTAL="FACULTY",
        HTTP_X_CSRFTOKEN=browser.cookies["csrftoken"].value,
    )
    assert r_fac_login.status_code == 200, r_fac_login.json()
    assert "cms_sid_faculty" in browser.cookies
    assert browser.cookies["cms_sid_admin"].value == adm_sid

    # 3. Sign in to Student Portal inside the same browser
    r_stu_login = browser.post(
        "/api/auth/student/initiate/",
        {"register_number": "9925009001", "full_name": "Student Iso One"},
        format="json",
        HTTP_X_CMS_PORTAL="STUDENT",
        HTTP_X_CSRFTOKEN=browser.cookies["csrftoken"].value,
    )
    assert r_stu_login.status_code == 200, r_stu_login.json()
    assert "cms_sid_student" in browser.cookies
    assert browser.cookies["cms_sid_admin"].value == adm_sid

    # All 3 active portals remain simultaneously authenticated in the same cookie jar
    assert browser.get("/api/auth/me/", HTTP_X_CMS_PORTAL="ADMIN").json()["user"]["username"] == "adm_iso"
    assert browser.get("/api/auth/me/", HTTP_X_CMS_PORTAL="FACULTY").json()["user"]["username"] == "FAC_ISO_01"
    assert browser.get("/api/auth/me/", HTTP_X_CMS_PORTAL="STUDENT").json()["user"]["registration_number"] == "9925009001"

    # Also confirm _portal query param on GET requests routes to the scoped cookie cleanly
    assert browser.get("/api/auth/me/?_portal=ADMIN").json()["user"]["role"] == "ADMIN"
    assert browser.get("/api/auth/me/?_portal=FACULTY").json()["user"]["role"] == "FACULTY"

    # 4. Log out ONLY from Student Portal -> Admin & Faculty sessions MUST remain alive
    r_stu_out = browser.post(
        "/api/auth/logout/",
        {},
        format="json",
        HTTP_X_CMS_PORTAL="STUDENT",
        HTTP_X_CSRFTOKEN=browser.cookies["csrftoken"].value,
    )
    assert r_stu_out.status_code == 200
    assert browser.get("/api/auth/me/", HTTP_X_CMS_PORTAL="STUDENT").status_code in (401, 403)
    assert browser.get("/api/auth/me/", HTTP_X_CMS_PORTAL="ADMIN").json()["user"]["username"] == "adm_iso"
    assert browser.get("/api/auth/me/", HTTP_X_CMS_PORTAL="FACULTY").json()["user"]["username"] == "FAC_ISO_01"


@pytest.mark.django_db
def test_custom_template_placeholder_populated_from_student_answers() -> None:
    """Student answers for mapped custom questions populate matching {{PLACEHOLDER}} tokens in the PDF."""
    admin, _ = create_mfa_admin(username="adm_tpl", password="Password123!", full_name="Tpl Admin")
    stu1 = User.objects.create_user(
        username="9925009101",
        password="Password123!",
        role=UserRole.STUDENT,
        registration_number="9925009101",
        full_name="Aarav Nair",
        department="CSE",
        is_active=True,
    )
    stu2 = User.objects.create_user(
        username="9925009102",
        password="Password123!",
        role=UserRole.STUDENT,
        registration_number="9925009102",
        full_name="Meera Krishnan",
        department="CSE",
        is_active=True,
    )
    StudentMasterRecord.objects.create(registration_number="9925009101", full_name="Aarav Nair", department="CSE")
    StudentMasterRecord.objects.create(registration_number="9925009102", full_name="Meera Krishnan", department="CSE")

    tpl = inspect_and_store_template(
        _create_custom_placeholder_template_pdf(),
        "internship_tpl.pdf",
        "Internship Custom Placeholder Template",
        admin,
    )
    ct = CertificateType.objects.create(
        name="Summer Internship",
        category="Internship",
        template=tpl,
        require_faculty_approval=False,
        require_admin_approval=True,
        allow_direct_admin_approval=True,
    )

    adm_client = APIClient()
    adm_client.force_authenticate(user=admin)

    # Guardrail 1: reserved institutional placeholder cannot be bound to student input
    r_reserved = adm_client.post(
        f"/api/admin/certificate-types/{ct.id}/questions/",
        {
            "questions": [
                {
                    "order": 1,
                    "question_text": "Claimed Student Name",
                    "answer_type": "text",
                    "verification_mode": "supplementary",
                    "template_placeholder_key": "STUDENT_NAME",
                }
            ]
        },
        format="json",
    )
    assert r_reserved.status_code == 400
    assert "reserved" in r_reserved.json()["detail"].lower()

    # Guardrail 2: invalid placeholder syntax rejected
    r_bad_key = adm_client.post(
        f"/api/admin/certificate-types/{ct.id}/questions/",
        {
            "questions": [
                {
                    "order": 1,
                    "question_text": "Invalid Placeholder Question",
                    "answer_type": "text",
                    "verification_mode": "supplementary",
                    "template_placeholder_key": "123",
                }
            ]
        },
        format="json",
    )
    assert r_bad_key.status_code == 400

    # Configure two valid custom-placeholder questions (with brace & lowercase normalization)
    r_cfg = adm_client.post(
        f"/api/admin/certificate-types/{ct.id}/questions/",
        {
            "questions": [
                {
                    "order": 1,
                    "question_text": "Number of days you have done internship",
                    "answer_type": "number",
                    "is_required": True,
                    "verification_mode": "supplementary",
                    "template_placeholder_key": "{{ internship days }}",
                },
                {
                    "order": 2,
                    "question_text": "Project topic completed",
                    "answer_type": "text",
                    "is_required": True,
                    "verification_mode": "supplementary",
                    "template_placeholder_key": "project_topic",
                },
            ]
        },
        format="json",
    )
    assert r_cfg.status_code == 200, r_cfg.json()
    saved_qs = r_cfg.json()["questions"]
    assert saved_qs[0]["template_placeholder_key"] == "INTERNSHIP_DAYS"
    assert saved_qs[1]["template_placeholder_key"] == "PROJECT_TOPIC"

    # Security check: Student endpoint MUST NOT disclose internal template_placeholder_key metadata
    stu1_client = APIClient()
    stu1_client.force_authenticate(user=stu1)
    r_stu_qs = stu1_client.get(f"/api/student/certificate-types/{ct.id}/questions/")
    assert r_stu_qs.status_code == 200
    assert "template_placeholder_key" not in r_stu_qs.json()["questions"][0]

    # Admin view of the same endpoint still sees internal template_placeholder_key
    r_adm_qs = adm_client.get(f"/api/student/certificate-types/{ct.id}/questions/")
    assert r_adm_qs.status_code == 200
    assert r_adm_qs.json()["questions"][0]["template_placeholder_key"] == "INTERNSHIP_DAYS"

    # Student 1 submits "24" days and "Zero Trust Telemetry"
    r_sub1 = stu1_client.post(
        "/api/student/requests/",
        {
            "certificate_type_id": str(ct.id),
            "question_version": r_cfg.json()["question_version"],
            "answers": [
                {"question_id": saved_qs[0]["id"], "order": 1, "answer": "24"},
                {"question_id": saved_qs[1]["id"], "order": 2, "answer": "Zero Trust Telemetry"},
            ],
        },
        format="json",
    )
    assert r_sub1.status_code == 201, r_sub1.json()
    req1_id = r_sub1.json()["request"]["id"]

    # Student 2 submits numeric "0" to confirm zero answers are NOT treated as empty
    stu2_client = APIClient()
    stu2_client.force_authenticate(user=stu2)
    r_sub2 = stu2_client.post(
        "/api/student/requests/",
        {
            "certificate_type_id": str(ct.id),
            "question_version": r_cfg.json()["question_version"],
            "answers": [
                {"question_id": saved_qs[0]["id"], "order": 1, "answer": "0"},
                {"question_id": saved_qs[1]["id"], "order": 2, "answer": "Audit Demo"},
            ],
        },
        format="json",
    )
    assert r_sub2.status_code == 201, r_sub2.json()
    req2_id = r_sub2.json()["request"]["id"]

    # Approve and generate both certificates
    for rid in (req1_id, req2_id):
        r_app = adm_client.post(f"/api/admin/certificate-requests/{rid}/decision/", {"decision": "approve"}, format="json")
        assert r_app.status_code == 200, r_app.json()
        r_gen = adm_client.post(f"/api/admin/certificate-requests/{rid}/generate/", {}, format="json")
        assert r_gen.status_code in (200, 201), r_gen.json()

    cert1 = IssuedCertificate.objects.get(request_id=req1_id)
    with fitz.open(stream=load_decrypted_certificate_pdf(cert1), filetype="pdf") as pdf1:
        text1 = "\n".join(page.get_text("text") for page in pdf1).replace("\xa0", " ")
    assert "Aarav Nair" in text1
    assert "24" in text1
    assert "Zero Trust Telemetry" in text1
    assert "{{" not in text1

    cert2 = IssuedCertificate.objects.get(request_id=req2_id)
    with fitz.open(stream=load_decrypted_certificate_pdf(cert2), filetype="pdf") as pdf2:
        text2 = "\n".join(page.get_text("text") for page in pdf2).replace("\xa0", " ")
    assert "Meera Krishnan" in text2
    assert "0" in text2
    assert "{{" not in text2
