"""Tests for Master Data Retention, Archival/Deletion Lifecycle, Zero Hardcoding, and Online Admin Security."""

from __future__ import annotations

import io
from datetime import date

import fitz
import openpyxl
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from rest_framework.test import APIClient

from apps.accounts.models import FacultyPermission, User, UserRole
from apps.audit.models import AuditLog
from apps.certificates.models import CertificateRequest, CertificateType, IssuedCertificate, RequestStatus
from apps.certificates.pdf_service import format_cert_number, inspect_and_store_template
from apps.masterdata.models import MasterWorkbook, StudentMasterRecord


def _excel_with_batches() -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "CohortMaster"
    cur_yr = date.today().year
    ws.append(["Graduation Year", "Batch", "Register Number", "Student Name", "Department", "Email"])
    ws.append([cur_yr, f"{cur_yr - 4}-{cur_yr}", "SYN1001", "Active Pending Student", "BioTech", "syn1001@example.edu"])
    ws.append([cur_yr - 1, f"{cur_yr - 5}-{cur_yr - 1}", "SYN1002", "Issued History Grad", "BioTech", "syn1002@example.edu"])
    ws.append([cur_yr - 8, f"{cur_yr - 12}-{cur_yr - 8}", "SYN1003", "Eligible Purge Grad", "Civil", "syn1003@example.edu"])
    ws.append([cur_yr - 1, f"{cur_yr - 5}-{cur_yr - 1}", "SYN1004", "Recent Grad Within Retention", "Civil", "syn1004@example.edu"])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _mini_template_pdf() -> bytes:
    doc = fitz.open()
    page = doc.new_page(width=595, height=420)
    page.insert_text((72, 100), "{{STUDENT_NAME}}", fontsize=18)
    page.insert_text((72, 140), "{{REGISTER_NUMBER}}", fontsize=12)
    page.insert_text((72, 170), "{{CERTIFICATE_NUMBER}}", fontsize=12)
    return doc.tobytes()


@pytest.mark.django_db
def test_master_data_retention_lifecycle_dependency_checks_and_cli() -> None:
    cur_yr = date.today().year
    admin = User.objects.create_user(username="ret_adm", password="StrongAdm!2026", role=UserRole.ADMIN, is_active=True)
    c_adm = APIClient()
    c_adm.force_authenticate(user=admin)

    # 1. Import workbook with Batch & Graduation Year columns in arbitrary order
    up = c_adm.post("/api/admin/workbooks/", {"file": SimpleUploadedFile("cohort.xlsx", _excel_with_batches())}, format="multipart")
    assert up.status_code == 201
    wb_id = up.json()["workbook"]["id"]
    imp = c_adm.post(f"/api/admin/workbooks/{wb_id}/import/", {"sheet_name": "CohortMaster"}, format="json")
    assert imp.status_code == 200
    assert imp.json()["valid_rows"] == 4

    r1 = StudentMasterRecord.objects.get(registration_number="SYN1001")
    r2 = StudentMasterRecord.objects.get(registration_number="SYN1002")
    r3 = StudentMasterRecord.objects.get(registration_number="SYN1003")
    assert r1.graduation_year == cur_yr
    assert r3.graduation_year == cur_yr - 8
    assert r3.batch_label == f"{cur_yr - 12}-{cur_yr - 8}"

    # 2. Configure PortalConfiguration (no hardcoded institution prefix) & Retention Policy (5y)
    pcfg = c_adm.put(
        "/api/admin/portal-config/",
        {"institution_name": "Example Tech University", "institution_code": "ETU", "default_department_code": "BIO"},
        format="json",
    )
    assert pcfg.status_code == 200
    pol = c_adm.put("/api/admin/retention-policy/", {"retention_years": 5, "archive_before_delete": True}, format="json")
    assert pol.status_code == 200

    # Dynamic CertificateType creation reflects PortalConfiguration instead of hardcoded institution codes
    tpl = inspect_and_store_template(_mini_template_pdf(), "mini.pdf", "Mini Template", admin)
    ct_resp = c_adm.post("/api/admin/certificate-types/", {"name": "Honors Award", "template_id": str(tpl.id)}, format="json")
    assert ct_resp.status_code == 201
    ct_obj = CertificateType.objects.get(id=ct_resp.json()["certificate_type"]["id"])
    full_no, _, _ = format_cert_number(ct_obj, 1)
    assert full_no.startswith(f"ETU/BIO/Honors/{cur_yr} ")

    # 3. Link synthetic student workflows:
    # SYN1001 has pending SUBMITTED request -> blocks BOTH archive & permanent deletion
    # SYN1002 has ISSUED request + certificate -> allows archive, BLOCKS permanent deletion!
    stu1 = User.objects.create_user(username="SYN1001", password="Unusable!", role=UserRole.STUDENT, registration_number="SYN1001", full_name=r1.full_name, department=r1.department)
    stu2 = User.objects.create_user(username="SYN1002", password="Unusable!", role=UserRole.STUDENT, registration_number="SYN1002", full_name=r2.full_name, department=r2.department)
    CertificateRequest.objects.create(reference_number="REQ-SYN-1", student=stu1, certificate_type=ct_obj, status=RequestStatus.SUBMITTED)
    req2 = CertificateRequest.objects.create(reference_number="REQ-SYN-2", student=stu2, certificate_type=ct_obj, status=RequestStatus.ISSUED)
    IssuedCertificate.objects.create(
        request=req2, student=stu2, certificate_type=ct_obj,
        certificate_number="ETU/BIO/Honors/001", serial_number=1, storage_name="fake.pdf.enc", issued_by=admin,
    )

    # 4. Dry-run preview archiving cohort [SYN1001, SYN1002, SYN1003, SYN1004]
    prev = c_adm.post(
        "/api/admin/master-records/lifecycle/",
        {
            "operation": "archive",
            "dry_run": True,
            "filters": {"registration_numbers": ["SYN1001", "SYN1002", "SYN1003", "SYN1004"]},
        },
        format="json",
    )
    assert prev.status_code == 200
    assert prev.json()["workbook_untouched"] is True
    assert prev.json()["summary"]["eligible_count"] == 3  # SYN1002, SYN1003, SYN1004
    assert prev.json()["summary"]["blocked_count"] == 1   # SYN1001 blocked by pending request

    # Execute archive via API
    arch = c_adm.post(
        "/api/admin/master-records/lifecycle/",
        {
            "operation": "archive",
            "dry_run": False,
            "reason": "Annual post-graduation archival",
            "expected_eligible_count": 3,
            "filters": {"registration_numbers": ["SYN1001", "SYN1002", "SYN1003", "SYN1004"]},
        },
        format="json",
    )
    assert arch.status_code == 200
    assert arch.json()["affected_count"] == 3
    assert arch.json()["skipped_count"] == 1
    stu2.refresh_from_db()
    assert stu2.is_active is False  # Archived student login disabled
    assert IssuedCertificate.objects.filter(student=stu2).exists()  # Historical cert intact!

    # Archived student cannot initiate login
    anon = APIClient()
    denied_login = anon.post("/api/auth/student/initiate/", {"register_number": "SYN1002", "full_name": "Issued History Grad"}, format="json")
    assert denied_login.status_code == 401

    # 5. Test permanent deletion guards:
    # Re-authenticate Admin first? Test missing re-auth is rejected with 403!
    unauth_del = c_adm.post(
        "/api/admin/master-records/lifecycle/",
        {
            "operation": "permanent_delete",
            "dry_run": False,
            "reason": "Purge test",
            "confirm_phrase": "PERMANENTLY DELETE",
            "filters": {"registration_numbers": ["SYN1003"]},
        },
        format="json",
    )
    assert unauth_del.status_code == 403
    assert unauth_del.json()["reauth_required"] is True

    # Re-authenticate and run dry-run for permanent deletion across SYN1002, SYN1003, SYN1004:
    # SYN1002 blocked (issued cert + history), SYN1004 blocked (within 5y retention), SYN1003 eligible!
    assert c_adm.post("/api/auth/reauthenticate/", {"password": "StrongAdm!2026"}, format="json").status_code == 200
    del_prev = c_adm.post(
        "/api/admin/master-records/lifecycle/",
        {
            "operation": "permanent_delete",
            "dry_run": True,
            "filters": {"registration_numbers": ["SYN1002", "SYN1003", "SYN1004"]},
        },
        format="json",
    )
    assert del_prev.json()["summary"]["eligible_count"] == 1
    assert del_prev.json()["eligible_records"][0]["registration_number"] == "SYN1003"
    assert del_prev.json()["summary"]["blocked_count"] == 2

    del_exec = c_adm.post(
        "/api/admin/master-records/lifecycle/",
        {
            "operation": "permanent_delete",
            "dry_run": False,
            "reason": "Purge expired unreferenced record past 5y retention",
            "expected_eligible_count": 1,
            "confirm_phrase": "PERMANENTLY DELETE",
            "filters": {"registration_numbers": ["SYN1002", "SYN1003", "SYN1004"]},
        },
        format="json",
    )
    assert del_exec.status_code == 200
    assert del_exec.json()["affected_count"] == 1
    assert not StudentMasterRecord.objects.filter(registration_number="SYN1003").exists()
    assert StudentMasterRecord.objects.filter(registration_number="SYN1002").exists()
    assert StudentMasterRecord.objects.filter(registration_number="SYN1004").exists()
    # Original MasterWorkbook row remains completely intact!
    assert MasterWorkbook.objects.filter(id=wb_id).exists()
    assert AuditLog.objects.filter(action="master_data_permanent_delete").exists()

    # 6. CLI management command dry-run & restore verification
    out_buf = io.StringIO()
    call_command(
        "master_data_lifecycle",
        "--action", "restore",
        "--reg-nos", "SYN1004",
        "--execute",
        "--confirm-count", "1",
        "--reason", "CLI cohort restoration test",
        "--actor", "ret_adm",
        stdout=out_buf,
    )
    r4 = StudentMasterRecord.objects.get(registration_number="SYN1004")
    assert r4.is_archived is False


@pytest.mark.django_db
def test_master_data_only_student_truth_and_online_admin_controls() -> None:
    admin = User.objects.create_user(username="truth_adm", password="StrongAdm!2026", role=UserRole.ADMIN, is_active=True)
    fac = User.objects.create_user(username="truth_fac", password="StrongFac!2026", role=UserRole.FACULTY, is_active=True)
    FacultyPermission.objects.create(faculty=fac, can_view_requests=True, can_edit_student_info=True)

    c_adm = APIClient()
    c_adm.force_authenticate(user=admin)

    # Cannot manually invent a student user outside Master Data!
    fake_stu = c_adm.post(
        "/api/admin/users/",
        {"role": "STUDENT", "registration_number": "FAKE999", "full_name": "Invented Student", "department": "Mythology"},
        format="json",
    )
    assert fake_stu.status_code == 400

    # When StudentMasterRecord exists, Admin user creation ignores fake names & pulls strictly from Master Data
    StudentMasterRecord.objects.create(registration_number="SYN2001", full_name="Authoritative Name", department="Physics", batch_label="2024-2028", graduation_year=2028)
    ok_stu = c_adm.post(
        "/api/admin/users/",
        {"role": "STUDENT", "registration_number": "SYN2001", "full_name": "Overridden Name", "department": "WrongDept"},
        format="json",
    )
    assert ok_stu.status_code == 201
    assert ok_stu.json()["user"]["full_name"] == "Authoritative Name"
    assert ok_stu.json()["user"]["department"] == "Physics"

    # Online Admin service endpoint rejects host OS poweroff/reboot (403) and requires reauth
    assert c_adm.post(
        "/api/admin/app-services/",
        {"action": "reboot"},
        format="json",
        HTTP_CF_CONNECTING_IP="203.0.113.10",
    ).status_code == 403
    assert c_adm.post(
        "/api/admin/app-services/",
        {"action": "restart_worker"},
        format="json",
        HTTP_CF_CONNECTING_IP="203.0.113.10",
    ).status_code == 403  # Reauth required
