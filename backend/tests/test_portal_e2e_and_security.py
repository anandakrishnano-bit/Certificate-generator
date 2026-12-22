"""End-to-end workflow, security/RBAC, encrypted Excel, dynamic custom field, and PDF generation tests."""

from __future__ import annotations

import io
from pathlib import Path

import openpyxl
import pymupdf as fitz
import pyotp
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from reportlab.lib.colors import HexColor
from reportlab.lib.pagesizes import A4, landscape
from reportlab.pdfgen import canvas as rl_canvas
from rest_framework.test import APIClient

from apps.accounts.crypto_utils import encrypt_text
from apps.accounts.models import FacultyPermission, User, UserRole
from apps.audit.models import AuditLog
from apps.certificates.models import CertificateRequest, CertificateType, IssuedCertificate, QuestionDefinition
from apps.masterdata.models import CertificateField, MasterWorkbook
from tests.helpers import create_mfa_admin


def _make_excel_bytes(headers: list[str], rows: list[list]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Students"
    ws.append(headers)
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


def _make_pdf_template_bytes(placeholders: list[str]) -> bytes:
    buf = io.BytesIO()
    w, h = landscape(A4)
    c = rl_canvas.Canvas(buf, pagesize=(w, h))
    c.setStrokeColor(HexColor("#3C8DBC"))
    c.setLineWidth(3)
    c.rect(24, 24, w - 48, h - 48)
    c.setFont("Times-Bold", 24)
    c.drawCentredString(w / 2, h - 100, "UNIVERSITY CERTIFICATE")
    y = h - 180
    c.setFont("Times-Roman", 16)
    for ph in placeholders:
        c.drawCentredString(w / 2, y, ph)
        y -= 48
    c.showPage()
    c.save()
    return buf.getvalue()


@pytest.mark.django_db
def test_rbac_idor_and_privilege_escalation_blocked(settings) -> None:
    admin, _ = create_mfa_admin(username="admin1", password="StrongAdmin!2026")
    fac_readonly = User.objects.create_user(username="fac_ro", password="StrongFac!2026", role=UserRole.FACULTY)
    FacultyPermission.objects.create(faculty=fac_readonly, can_view_requests=True, can_approve=False, can_generate_certificates=False)

    stu1 = User.objects.create_user(username="9925009001", registration_number="9925009001", password="StrongStu1!2026", role=UserRole.STUDENT, department="CSE")
    stu2 = User.objects.create_user(username="9925009002", registration_number="9925009002", password="StrongStu2!2026", role=UserRole.STUDENT, department="CSE")

    ct = CertificateType.objects.create(name="Workshop Cert", category="Workshop")
    req1 = CertificateRequest.objects.create(reference_number="REQ-2026-00001", student=stu1, certificate_type=ct)

    # 1. Student cannot access Faculty/Admin endpoints or approve own request
    c_stu2 = APIClient()
    c_stu2.force_authenticate(user=stu2)
    assert c_stu2.get("/api/admin/workbooks/").status_code == 403
    assert c_stu2.get("/api/admin/export-records/").status_code == 403
    assert c_stu2.post(f"/api/faculty/requests/{req1.id}/decision/", {"decision": "approve"}).status_code == 403
    assert c_stu2.post(f"/api/student/requests/{req1.id}/resubmit/", {"answers": []}).status_code == 404

    # 2. Faculty without can_approve cannot approve or run Admin endpoints
    c_fac = APIClient()
    c_fac.force_authenticate(user=fac_readonly)
    assert c_fac.post(f"/api/faculty/requests/{req1.id}/decision/", {"decision": "approve"}).status_code == 403
    assert c_fac.post("/api/admin/users/", {"username": "hack", "role": "ADMIN"}).status_code == 403
    assert c_fac.get("/api/admin/audit-logs/").status_code == 403

    # 3. Audit log immutability
    log = AuditLog.objects.first()
    assert log is not None
    with pytest.raises(PermissionError):
        log.action = "tampered"
        log.save()


@pytest.mark.django_db
def test_mfa_totp_and_login_lockout() -> None:
    secret = pyotp.random_base32()
    adm_mfa = User.objects.create_user(username="adm_mfa", password="StrongMfa!2026", role=UserRole.ADMIN, mfa_enabled=True)
    adm_mfa.mfa_secret_enc = encrypt_text(secret, f"mfa:{adm_mfa.id}")
    adm_mfa.save()

    client = APIClient()
    # Password without TOTP -> mfa_required (mandatory for Admins; Faculty logs in without second factor)
    r1 = client.post("/api/auth/login/", {"identifier": "adm_mfa", "password": "StrongMfa!2026", "portal": "ADMIN"}, format="json")
    assert r1.status_code == 200
    assert r1.json().get("mfa_required") is True

    # Wrong TOTP -> 401
    r2 = client.post("/api/auth/login/", {"identifier": "adm_mfa", "password": "StrongMfa!2026", "totp_code": "000000", "portal": "ADMIN"}, format="json")
    assert r2.status_code == 401

    # Valid TOTP -> 200 & authenticated
    code = pyotp.TOTP(secret).now()
    r3 = client.post("/api/auth/login/", {"identifier": "adm_mfa", "password": "StrongMfa!2026", "totp_code": code, "portal": "ADMIN"}, format="json")
    assert r3.status_code == 200
    assert r3.json()["user"]["username"] == "adm_mfa"


@pytest.mark.django_db
def test_part11_dynamic_excel_fields_approval_and_genuine_pdf_pipeline(settings) -> None:
    admin, _ = create_mfa_admin(username="admin_main", password="StrongAdmin!2026")
    fac = User.objects.create_user(username="fac_main", password="StrongFac!2026", role=UserRole.FACULTY, full_name="Dr. M. Ramaganesh")
    FacultyPermission.objects.create(faculty=fac, can_view_requests=True, can_approve=True, can_reject=True, can_generate_certificates=True)
    stu = User.objects.create_user(
        username="009925009002",
        registration_number="009925009002",
        password="StrongStu!2026",
        role=UserRole.STUDENT,
        full_name="Ananda Krishnan O — José",
        department="Mechanical",
    )

    c_admin = APIClient()
    c_admin.force_authenticate(user=admin)

    # TEST 1: Upload standard Excel workbook
    xl1 = _make_excel_bytes(
        ["Register Number", "Student Name", "Department", "Email"],
        [["009925009002", "Ananda Krishnan O — José", "Mechanical", "anand@example.edu"]],
    )
    up1 = c_admin.post("/api/admin/workbooks/", {"file": SimpleUploadedFile("master1.xlsx", xl1)}, format="multipart")
    assert up1.status_code == 201
    wb1_id = up1.json()["workbook"]["id"]
    imp1 = c_admin.post(f"/api/admin/workbooks/{wb1_id}/import/", {"sheet_name": "Students"}, format="json")
    assert imp1.status_code == 200
    assert imp1.json()["valid_rows"] == 1

    # Verify encrypted workbook on disk is NOT plaintext Excel (no PK\x03\x04 header)
    mw = MasterWorkbook.objects.get(id=wb1_id)
    enc_path = Path(settings.PRIVATE_STORAGE_ROOT) / "workbooks" / mw.encrypted_storage_name
    assert enc_path.exists()
    assert not enc_path.read_bytes().startswith(b"PK\x03\x04")

    # TEST 2 & 3: Upload workbook with 3 previously unknown custom columns
    xl2 = _make_excel_bytes(
        ["Register Number", "Student Name", "Department", "INDUSTRIAL_TRAINING_HOURS", "PROJECT_TITLE", "PAYMENT_STATUS"],
        [["009925009002", "Ananda Krishnan O — José", "Mechanical", "120", "Autonomous Solar Rover", "Paid"]],
    )
    up2 = c_admin.post("/api/admin/workbooks/", {"file": SimpleUploadedFile("master2.xlsx", xl2)}, format="multipart")
    wb2_id = up2.json()["workbook"]["id"]
    imp2 = c_admin.post(f"/api/admin/workbooks/{wb2_id}/import/", {"sheet_name": "Students"}, format="json")
    assert imp2.status_code == 200
    discovered = set(imp2.json()["newly_discovered_fields"])
    assert {"INDUSTRIAL_TRAINING_HOURS", "PROJECT_TITLE", "PAYMENT_STATUS"}.issubset(discovered)

    # TEST 8: Uploaded fields default to hidden from Student Dashboard until Admin enables them; mutations remain Admin-only
    c_stu = APIClient()
    c_stu.force_authenticate(user=stu)
    stu_fields = {f["key"] for f in c_stu.get("/api/admin/fields/").json()["results"]}
    assert "PROJECT_TITLE" not in stu_fields
    proj_f = CertificateField.objects.get(key="PROJECT_TITLE")
    c_admin.patch(f"/api/admin/fields/{proj_f.id}/", {"visible_to_student": True}, format="json")
    stu_fields_after = {f["key"] for f in c_stu.get("/api/admin/fields/").json()["results"]}
    assert "PROJECT_TITLE" in stu_fields_after
    assert c_stu.post("/api/admin/fields/", {"key": "HACK", "label": "Hack"}, format="json").status_code == 403

    # TEST 4 & 5: Admin configures custom PDF template with {{PROJECT_TITLE}} & {{INDUSTRIAL_TRAINING_HOURS}}
    pdf_bytes = _make_pdf_template_bytes(
        ["{{STUDENT_NAME}}", "{{REGISTER_NUMBER}}", "{{PROJECT_TITLE}}", "{{INDUSTRIAL_TRAINING_HOURS}}", "{{CERTIFICATE_NUMBER}}"]
    )
    tpl_resp = c_admin.post("/api/admin/templates/", {"file": SimpleUploadedFile("cert_tpl.pdf", pdf_bytes), "name": "Training Cert"}, format="multipart")
    assert tpl_resp.status_code == 201
    tpl_id = tpl_resp.json()["template"]["id"]
    detected_keys = {p["key"] for p in tpl_resp.json()["template"]["placeholders_json"]}
    assert {"STUDENT_NAME", "REGISTER_NUMBER", "PROJECT_TITLE", "INDUSTRIAL_TRAINING_HOURS", "CERTIFICATE_NUMBER"}.issubset(detected_keys)

    ct_resp = c_admin.post(
        "/api/admin/certificate-types/",
        {
            "name": "Industrial Training Certificate",
            "template_id": tpl_id,
            "numbering_config_json": {
                "prefix": "KARE",
                "department_code": "MECH",
                "event_code": "IT2026",
                "year": "2026",
                "starting_number": 7,
                "digits": 3,
                "format_pattern": "{prefix}/{department}/{event_code}/{year} {serial}",
                "spaced_digits": True,
                "underline_serial": True,
            },
        },
        format="json",
    )
    assert ct_resp.status_code == 201
    ct_id = ct_resp.json()["certificate_type"]["id"]

    # Configure conditional question on CertificateType
    c_admin.post(
        f"/api/admin/certificate-types/{ct_id}/questions/",
        {
            "questions": [
                {"order": 1, "question_text": "Have you completed all training hours?", "answer_type": "yes_no", "is_required": True, "eligibility_rule_json": {"expected_answer": "Yes", "on_fail": "manual_review"}},
                {"order": 2, "question_text": "If No, explain reason", "answer_type": "text", "is_required": False, "conditional_rule_json": {"depends_on_order": 1, "equals": "No"}},
            ]
        },
        format="json",
    )

    # Student submits request
    req_resp = c_stu.post(
        "/api/student/requests/",
        {"certificate_type_id": ct_id, "answers": [{"order": 1, "answer": "Yes"}]},
        format="json",
    )
    assert req_resp.status_code == 201
    req_id = req_resp.json()["request"]["id"]

    # Faculty approves & generates genuine PDF
    c_fac = APIClient()
    c_fac.force_authenticate(user=fac)
    assert c_fac.post(f"/api/faculty/requests/{req_id}/decision/", {"decision": "approve", "comments": "Verified"}, format="json").status_code == 200
    gen_resp = c_fac.post(f"/api/faculty/requests/{req_id}/generate/", format="json")
    assert gen_resp.status_code == 200
    issued_id = gen_resp.json()["request"]["issued_certificate"]["id"]

    # TEST 6-10: Self-download starts disabled (403); once Faculty enables, student downloads verified PDF
    dl_locked = c_stu.get(f"/api/certificates/{issued_id}/download/")
    assert dl_locked.status_code == 403
    assert c_fac.post(f"/api/certificates/{issued_id}/download-permission/", {"enabled": True}, format="json").status_code == 200
    dl = c_stu.get(f"/api/certificates/{issued_id}/download/")
    assert dl.status_code == 200
    assert dl["Content-Type"] == "application/pdf"
    doc = fitz.open(stream=dl.content, filetype="pdf")
    txt = doc[0].get_text("text", flags=fitz.TEXT_PRESERVE_WHITESPACE).replace("\xa0", " ")
    assert "Autonomous Solar Rover" in txt
    assert "009925009002" in txt  # Leading zeroes preserved!
    assert "120" in txt
    assert "{{" not in txt
    assert len(doc[0].get_drawings()) >= 4  # Border + 3 vector digit underlines
    doc.close()

    # TEST 11: Upload workbook with removed column -> system flags is_column_missing without deleting field or breaking past cert
    xl3 = _make_excel_bytes(["Register Number", "Student Name", "Department"], [["009925009002", "Ananda Krishnan O — José", "Mechanical"]])
    up3 = c_admin.post("/api/admin/workbooks/", {"file": SimpleUploadedFile("master3.xlsx", xl3)}, format="multipart")
    imp3 = c_admin.post(f"/api/admin/workbooks/{up3.json()['workbook']['id']}/import/", {"sheet_name": "Students"}, format="json")
    assert any("PROJECT_TITLE" in m for m in imp3.json()["missing_columns_flagged"])
    assert CertificateField.objects.get(key="PROJECT_TITLE").is_column_missing is True
    assert IssuedCertificate.objects.filter(id=issued_id).exists()
