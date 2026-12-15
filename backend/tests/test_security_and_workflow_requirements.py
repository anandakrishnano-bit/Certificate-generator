"""Comprehensive tests for Security Review fixes & Workflow/MasterData/Question Builder requirements."""

from __future__ import annotations

import io
from pathlib import Path

import openpyxl
import pymupdf as fitz
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from rest_framework.test import APIClient

from apps.accounts.models import FacultyPermission, User, UserRole
from apps.accounts.storage_backend import private_storage
from apps.audit.models import AuditLog
from apps.certificates.models import (
    CertificateRequest,
    CertificateTemplate,
    CertificateType,
    IssuedCertificate,
    QuestionDefinition,
    RequestStatus,
)
from apps.masterdata.models import MasterWorkbook, StudentMasterRecord
from tests.helpers import create_mfa_admin, reauth_with_totp


def _excel_bytes(headers: list[str], rows: list[list[str]]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws.append(headers)
    for row in rows:
        ws.append(row)
    bio = io.BytesIO()
    wb.save(bio)
    return bio.getvalue()


def _pdf_template_bytes() -> bytes:
    doc = fitz.open()
    p = doc.new_page(width=842, height=595)
    p.draw_rect(fitz.Rect(20, 20, 822, 575), color=(0, 0, 0), width=1.5)
    p.insert_text((100, 220), "Awarded to {{STUDENT_NAME}} ({{REGISTER_NUMBER}})", fontsize=18)
    p.insert_text((100, 300), "Certificate No: {{CERTIFICATE_NUMBER}}", fontsize=14)
    out = doc.write()
    doc.close()
    return out


@pytest.mark.django_db
def test_student_auth_hardening_activation_code_removed_and_path_traversal_blocked() -> None:
    # 1. Path traversal in private storage strictly rejected
    with pytest.raises(ValueError):
        private_storage.get_bytes("../secret.txt")
    with pytest.raises(ValueError):
        private_storage.put_bytes("../../outside.txt", b"bad")

    # 2. Removed activation code endpoint returns 404
    admin, adm_secret = create_mfa_admin(username="adm_sec", password="StrongAdmin!2026")
    c_adm = APIClient()
    c_adm.force_authenticate(user=admin)
    assert c_adm.post("/api/admin/student-activation-code/", {"registration_number": "S100"}, format="json").status_code == 404

    # 3. Student auth with SMTP configured issues OTP via email (not in HTTP body)
    StudentMasterRecord.objects.create(
        registration_number="S100",
        full_name="Karthik Subramanian",
        department="ECE",
        email="karthik@example.edu",
    )
    anon = APIClient()
    with override_settings(EMAIL_HOST="smtp.example.org", EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend"):
        from django.core import mail

        init = anon.post(
            "/api/auth/student/initiate/",
            {
                "register_number": "S100",
                "full_name": "Karthik Subramanian",
                "verification_email": "karthik@example.edu",
                "passcode": "KarthikPass99",
            },
            format="json",
        )
        assert init.status_code == 200
        assert init.json()["otp_required"] is True
        assert "dev_verification_code" not in init.json()
        assert len(mail.outbox) == 1
        otp_line = [ln for ln in mail.outbox[0].body.splitlines() if "is:" in ln][0]
        otp_code = otp_line.split("is:")[-1].strip()

        ver = anon.post(
            "/api/auth/student/verify/",
            {"challenge_id": init.json()["challenge_id"], "code": otp_code, "passcode": "KarthikPass99"},
            format="json",
        )
        assert ver.status_code == 200
        assert ver.json()["user"]["role"] == "STUDENT"

    # 4. Admin passcode reset clears passcode and forces re-verification
    stu_u = User.objects.get(username="S100")
    assert stu_u.has_usable_password() is True
    reauth_with_totp(c_adm, "StrongAdmin!2026", adm_secret)
    rst = c_adm.patch(f"/api/admin/users/{stu_u.id}/", {"reset_passcode": True}, format="json")
    assert rst.status_code == 200
    stu_u.refresh_from_db()
    assert stu_u.has_usable_password() is False


@pytest.mark.django_db
def test_under_review_workflow_and_download_permission_controls() -> None:
    admin, _ = create_mfa_admin(username="adm_wf", password="StrongAdmin!2026", full_name="Admin WF")
    fac_auth = User.objects.create_user(username="fac_wf", password="StrongFac!2026", role=UserRole.FACULTY, full_name="Faculty Approver")
    FacultyPermission.objects.create(
        faculty=fac_auth, can_view_requests=True, can_approve=True, can_reject=True, can_generate_certificates=True
    )
    fac_readonly = User.objects.create_user(username="fac_ro", password="StrongFac!2026", role=UserRole.FACULTY, full_name="Faculty Viewer")
    FacultyPermission.objects.create(faculty=fac_readonly, can_view_requests=True, can_approve=False, can_generate_certificates=False)

    StudentMasterRecord.objects.create(
        registration_number="STU501", full_name="Divya Menon", department="CSE", email="divya@example.edu"
    )
    stu = User.objects.create_user(
        username="STU501", password="StuPass501!", role=UserRole.STUDENT, registration_number="STU501", full_name="Divya Menon", department="CSE"
    )
    other_stu = User.objects.create_user(
        username="STU502", password="StuPass502!", role=UserRole.STUDENT, registration_number="STU502", full_name="Other Student", department="CSE"
    )

    c_adm = APIClient()
    c_adm.force_authenticate(user=admin)
    tpl_r = c_adm.post("/api/admin/templates/", {"file": SimpleUploadedFile("tpl.pdf", _pdf_template_bytes()), "name": "WF Template"}, format="multipart")
    tpl_id = tpl_r.json()["template"]["id"]
    ct = CertificateType.objects.create(name="Completion Cert", template_id=tpl_id, require_faculty_approval=True, require_admin_approval=True)
    req_obj = CertificateRequest.objects.create(reference_number="REQ-WF-501", student=stu, certificate_type=ct)

    c_fac = APIClient()
    c_fac.force_authenticate(user=fac_auth)
    c_fac_ro = APIClient()
    c_fac_ro.force_authenticate(user=fac_readonly)
    c_stu = APIClient()
    c_stu.force_authenticate(user=stu)
    c_other = APIClient()
    c_other.force_authenticate(user=other_stu)

    # 1. Faculty marks UNDER_REVIEW -> persists real status + audit + history
    ur = c_fac.post(f"/api/faculty/requests/{req_obj.id}/decision/", {"decision": "under_review", "comments": "Checking credits"}, format="json")
    assert ur.status_code == 200
    assert ur.json()["request"]["status"] == RequestStatus.UNDER_REVIEW
    assert ur.json()["request"]["faculty_decision"] == "UNDER_REVIEW"

    # 2. Faculty approves -> PENDING_ADMIN_APPROVAL; Admin marks UNDER_REVIEW -> approves -> generates
    assert c_fac.post(f"/api/faculty/requests/{req_obj.id}/decision/", {"decision": "approve", "comments": "Verified"}, format="json").status_code == 200
    adm_ur = c_adm.post(f"/api/admin/certificate-requests/{req_obj.id}/decision/", {"decision": "under_review", "comments": "Admin verifying seal"}, format="json")
    assert adm_ur.status_code == 200
    assert adm_ur.json()["request"]["status"] == RequestStatus.UNDER_REVIEW
    assert c_adm.post(f"/api/admin/certificate-requests/{req_obj.id}/decision/", {"decision": "approve", "comments": "Final OK"}, format="json").status_code == 200
    gen = c_adm.post(f"/api/admin/certificate-requests/{req_obj.id}/generate/", {}, format="json")
    assert gen.status_code == 200
    cert_id = gen.json()["request"]["issued_certificate"]["id"]
    assert gen.json()["request"]["issued_certificate"]["student_download_enabled"] is False

    # 3. Backend strictly enforces disabled download for owning student, while Admin/Faculty can still preview
    assert c_stu.get(f"/api/certificates/{cert_id}/download/").status_code == 403
    assert c_fac.get(f"/api/certificates/{cert_id}/download/").status_code == 200

    # 4. Unauthorized users cannot toggle download permission
    assert c_stu.post(f"/api/certificates/{cert_id}/download-permission/", {"enabled": True}, format="json").status_code == 403
    assert c_fac_ro.post(f"/api/certificates/{cert_id}/download-permission/", {"enabled": True}, format="json").status_code == 403

    # 5. Authorized faculty enables download -> student downloads 200; other student STILL 403; disable blocks again
    en = c_fac.post(f"/api/certificates/{cert_id}/download-permission/", {"enabled": True}, format="json")
    assert en.status_code == 200
    assert en.json()["request"]["issued_certificate"]["student_download_enabled"] is True
    assert AuditLog.objects.filter(action="certificate_download_permission_changed", target_id=cert_id).exists()
    assert c_stu.get(f"/api/certificates/{cert_id}/download/").status_code == 200
    assert c_other.get(f"/api/certificates/{cert_id}/download/").status_code == 403

    dis = c_adm.post(f"/api/certificates/{cert_id}/download-permission/", {"enabled": False}, format="json")
    assert dis.status_code == 200
    assert c_stu.get(f"/api/certificates/{cert_id}/download/").status_code == 403


@pytest.mark.django_db
def test_master_workbook_lifecycle_lazy_viewer_and_dynamic_question_mapping(settings) -> None:
    admin, adm_secret = create_mfa_admin(username="adm_md", password="StrongAdmin!2026", full_name="Admin MD")
    fac = User.objects.create_user(username="fac_md", password="StrongFac!2026", role=UserRole.FACULTY, full_name="Faculty MD")
    FacultyPermission.objects.create(faculty=fac, can_view_requests=True, can_approve=True)

    c_adm = APIClient()
    c_adm.force_authenticate(user=admin)
    c_fac = APIClient()
    c_fac.force_authenticate(user=fac)

    # 1. Upload Dataset A (with duplicate column header 'Contact'!) and Dataset B
    xl_a = _excel_bytes(
        ["Register Number", "Student Name", "Department", "Email", "Contact", "Contact", "Project Score"],
        [
            ["DS_A01", "Aarav Kumar", "CSE", "aarav@example.edu", "900001", "900002", "88"],
            ["DS_A02", "Meera Nair", "ECE", "meera@example.edu", "900003", "900004", "95"],
        ],
    )
    xl_b = _excel_bytes(
        ["Register Number", "Student Name", "Department", "Email"],
        [["DS_B01", "Rohan Verma", "MECH", "rohan@example.edu"]],
    )
    up_a = c_adm.post("/api/admin/workbooks/", {"file": SimpleUploadedFile("dataset_a.xlsx", xl_a)}, format="multipart").json()
    wb_a_id = up_a["workbook"]["id"]
    imp_a = c_adm.post(f"/api/admin/workbooks/{wb_a_id}/import/", {"sheet_name": "Sheet1"}, format="json").json()
    assert "Contact" in imp_a["duplicate_headers"]
    assert "Contact (Col 2)" in imp_a["headers"]

    up_b = c_adm.post("/api/admin/workbooks/", {"file": SimpleUploadedFile("dataset_b.xlsx", xl_b)}, format="multipart").json()
    wb_b_id = up_b["workbook"]["id"]
    c_adm.post(f"/api/admin/workbooks/{wb_b_id}/import/", {"sheet_name": "Sheet1"}, format="json")

    # 2. Lazy Master Data Viewer restricted strictly to Admin, supports search & pagination
    assert c_fac.get(f"/api/admin/workbooks/{wb_a_id}/records/").status_code == 403
    rec_page = c_adm.get(f"/api/admin/workbooks/{wb_a_id}/records/?q=Aarav&page=1&page_size=1")
    assert rec_page.status_code == 200
    assert rec_page.json()["total"] == 1
    assert rec_page.json()["results"][0]["registration_number"] == "DS_A01"

    # 3. Dynamic schema endpoint exposes columns without student PII
    schema = c_adm.get("/api/admin/workbooks/schema/")
    assert schema.status_code == 200
    assert "Aarav Kumar" not in str(schema.json())
    ds_a_schema = next(d for d in schema.json()["datasets"] if d["id"] == wb_a_id)
    assert any(c["column_name"] == "Project Score" for c in ds_a_schema["columns"])

    # 4. Question Builder creates & preserves typed validation + dynamic Master DB column mapping
    ct = CertificateType.objects.create(name="Honors Project Cert")
    q_save = c_adm.post(
        f"/api/admin/certificate-types/{ct.id}/questions/",
        {
            "questions": [
                {
                    "order": 1,
                    "question_text": "What is your project evaluation score?",
                    "help_text": "Enter score out of 100",
                    "answer_type": "number",
                    "is_required": True,
                    "validation_rules_json": {"min_value": "0", "max_value": "100"},
                    "verification_mode": "auto_compare",
                    "mapped_workbook_id": wb_a_id,
                    "mapped_column_name": "Project Score",
                }
            ]
        },
        format="json",
    )
    assert q_save.status_code == 200
    saved_q = q_save.json()["questions"][0]
    assert saved_q["mapped_workbook_id"] == wb_a_id
    assert saved_q["mapped_column_name"] == "Project Score"

    # Student enrolls and tests question validation + dynamic Master DB comparison
    stu_c = APIClient()
    assert stu_c.post(
        "/api/auth/student/initiate/",
        {"register_number": "DS_A01", "full_name": "Aarav Kumar", "verification_email": "aarav@example.edu", "passcode": "AaravPass9"},
        format="json",
    ).status_code == 200
    bad_ans = stu_c.post(
        "/api/student/requests/",
        {"certificate_type_id": str(ct.id), "answers": [{"question_id": saved_q["id"], "order": 1, "answer": "150"}]},
        format="json",
    )
    assert bad_ans.status_code == 400

    # Student submits mismatched value 70 (official = 88): NEVER auto-verified!
    ok_sub = stu_c.post(
        "/api/student/requests/",
        {"certificate_type_id": str(ct.id), "answers": [{"question_id": saved_q["id"], "order": 1, "answer": "70"}]},
        format="json",
    )
    assert ok_sub.status_code == 201
    req_id = ok_sub.json()["request"]["id"]
    insp = c_fac.get(f"/api/faculty/requests/{req_id}/")
    assert insp.status_code == 200
    rows = {r["question"]: r for r in insp.json()["request"]["verification_report"]["sections"]["side_by_side_verification"]}
    assert rows["What is your project evaluation score?"]["status"] == "MISMATCH"
    assert rows["What is your project evaluation score?"]["official_value"] == "88"

    # Issue certificate for DS_A01 so we test dependency-safe purge
    assert c_fac.post(f"/api/faculty/requests/{req_id}/decision/", {"decision": "approve"}, format="json").status_code == 200
    CertificateRequest.objects.filter(id=req_id).update(status=RequestStatus.ISSUED)
    IssuedCertificate.objects.create(
        request_id=req_id,
        student=User.objects.get(username="DS_A01"),
        certificate_type=ct,
        certificate_number="CERT-DEP-1",
        serial_number=1,
        storage_name="dummy.pdf.enc",
    )

    # 5. Soft delete Dataset A -> isolates Dataset B; Restore recovers DS_A02 cleanly
    sd = c_adm.delete(f"/api/admin/workbooks/{wb_a_id}/", {"reason": "Cleanup test"}, format="json")
    assert sd.status_code == 200
    assert StudentMasterRecord.objects.get(registration_number="DS_A02").is_archived is True
    assert StudentMasterRecord.objects.get(registration_number="DS_B01").is_archived is False

    # Inspecting question while dataset is soft-deleted handles it safely without crashing
    insp_del = c_fac.get(f"/api/faculty/requests/{req_id}/")
    assert insp_del.status_code == 200
    del_rows = {r["question"]: r for r in insp_del.json()["request"]["verification_report"]["sections"]["side_by_side_verification"]}
    assert del_rows["What is your project evaluation score?"]["status"] == "DATASET_DELETED"

    rst = c_adm.post(f"/api/admin/workbooks/{wb_a_id}/restore/", {}, format="json")
    assert rst.status_code == 200
    assert StudentMasterRecord.objects.get(registration_number="DS_A02").is_archived is False

    # 6. Permanent purge removes unreferenced DS_A02 + source file, preserves DS_A01 certificate history!
    enc_name = MasterWorkbook.objects.get(id=wb_a_id).encrypted_storage_name
    reauth_with_totp(c_adm, "StrongAdmin!2026", adm_secret)
    purge = c_adm.delete(
        f"/api/admin/workbooks/{wb_a_id}/?permanent=true",
        {"confirm_phrase": "PERMANENTLY DELETE", "reason": "Final test purge"},
        format="json",
    )
    assert purge.status_code == 200
    assert purge.json()["deleted_records"] == 1
    assert purge.json()["preserved_certificate_records"] == 1
    assert not MasterWorkbook.objects.filter(id=wb_a_id).exists()
    assert not StudentMasterRecord.objects.filter(registration_number="DS_A02").exists()
    assert StudentMasterRecord.objects.filter(registration_number="DS_A01").exists()
    assert IssuedCertificate.objects.filter(certificate_number="CERT-DEP-1").exists()
    assert not (Path(settings.PRIVATE_STORAGE_ROOT) / "workbooks" / enc_name).exists()
