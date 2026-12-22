"""Regression tests for concurrency, state machine guards, department IDOR, Excel duplicates, and audit chain."""

from __future__ import annotations

import io
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import openpyxl
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import IntegrityError
from django.test import RequestFactory
from rest_framework.test import APIClient

from apps.accounts.models import FacultyPermission, PasswordResetRequest, User, UserRole
from apps.audit.services import get_client_ip, record_audit, verify_audit_chain
from apps.certificates.models import CertificateRequest, CertificateType, RequestStatus
from apps.masterdata.excel_engine import import_and_discover_fields, store_encrypted_workbook
from apps.masterdata.models import StudentMasterRecord
from tests.helpers import create_mfa_admin, reauth_with_totp


def _excel_bytes(headers: list[str], rows: list[list[str]]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(headers)
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


@pytest.mark.django_db
def test_state_machine_optimistic_lock_and_duplicate_submission_blocked() -> None:
    admin, _ = create_mfa_admin(username="sm_adm", password="StrongAdm!2026")
    fac = User.objects.create_user(username="sm_fac", password="StrongFac!2026", role=UserRole.FACULTY)
    FacultyPermission.objects.create(
        faculty=fac,
        can_view_requests=True,
        can_approve=True,
        can_reject=True,
        allowed_departments=["CSE"],
    )
    stu_cse = User.objects.create_user(
        username="99101", registration_number="99101", password="StrongStu!2026", role=UserRole.STUDENT, department="CSE", full_name="CSE Student"
    )
    stu_ece = User.objects.create_user(
        username="99102", registration_number="99102", password="StrongStu!2026", role=UserRole.STUDENT, department="ECE", full_name="ECE Student"
    )
    StudentMasterRecord.objects.create(registration_number="99101", full_name="CSE Student", department="CSE")
    StudentMasterRecord.objects.create(registration_number="99102", full_name="ECE Student", department="ECE")
    ct = CertificateType.objects.create(name="Bonafide SM", category="Academic", require_faculty_approval=True, require_admin_approval=False)

    c_stu = APIClient()
    c_stu.force_authenticate(user=stu_cse)
    r1 = c_stu.post("/api/student/requests/", {"certificate_type_id": str(ct.id), "answers": []}, format="json")
    assert r1.status_code == 201
    req_id = r1.json()["request"]["id"]

    # Duplicate active submission is blocked with 409
    r_dup = c_stu.post("/api/student/requests/", {"certificate_type_id": str(ct.id), "answers": []}, format="json")
    assert r_dup.status_code == 409

    # Department IDOR check: CSE faculty cannot view ECE request
    req_ece = CertificateRequest.objects.create(reference_number="REQ-ECE-1", student=stu_ece, certificate_type=ct)
    c_fac = APIClient()
    c_fac.force_authenticate(user=fac)
    assert c_fac.get(f"/api/faculty/requests/{req_ece.id}/").status_code == 403
    assert c_fac.post(f"/api/faculty/requests/{req_ece.id}/decision/", {"decision": "approve"}, format="json").status_code == 403

    # Optimistic version mismatch returns 409
    stale = c_fac.post(f"/api/faculty/requests/{req_id}/decision/", {"decision": "approve", "version": 999}, format="json")
    assert stale.status_code == 409

    # Valid approval succeeds, second approval is blocked by state machine (409)
    ok = c_fac.post(f"/api/faculty/requests/{req_id}/decision/", {"decision": "approve", "comments": "OK", "version": 1}, format="json")
    assert ok.status_code == 200
    assert ok.json()["request"]["status"] == RequestStatus.APPROVED

    second = c_fac.post(f"/api/faculty/requests/{req_id}/decision/", {"decision": "approve", "comments": "Again"}, format="json")
    assert second.status_code == 409

    # Admin cannot reject already-approved request via decision endpoint
    c_adm = APIClient()
    c_adm.force_authenticate(user=admin)
    adm_bad = c_adm.post(f"/api/admin/certificate-requests/{req_id}/decision/", {"decision": "reject", "rejection_reason": "Late"}, format="json")
    assert adm_bad.status_code == 409


@pytest.mark.django_db
def test_duplicate_excel_row_does_not_overwrite_valid_master_record() -> None:
    admin, _ = create_mfa_admin(username="xl_adm", password="StrongAdm!2026")
    raw = _excel_bytes(
        ["Register Number", "Student Name", "Department", "Email"],
        [
            ["99201", "Original Valid Name", "CSE", "orig@example.edu"],
            ["99201", "Duplicate Spoofed Name", "ECE", "dup@example.edu"],
        ],
    )
    mw = store_encrypted_workbook(raw, "dups.xlsx", admin)
    summary = import_and_discover_fields(mw, sheet_name="Sheet", actor=admin)
    assert summary["valid_rows"] == 1
    assert summary["duplicate_rows"] == 1
    rec = StudentMasterRecord.objects.get(registration_number="99201")
    assert rec.full_name == "Original Valid Name"
    assert rec.is_valid is True


@pytest.mark.django_db(transaction=True)
def test_audit_chain_stays_intact_and_proxy_ip_spoofing_blocked() -> None:
    rf = RequestFactory()
    spoofed = rf.get("/api/health/", REMOTE_ADDR="198.51.100.77", HTTP_X_FORWARDED_FOR="10.0.0.1")
    assert get_client_ip(spoofed) == "198.51.100.77"

    trusted = rf.get("/api/health/", REMOTE_ADDR="127.0.0.1", HTTP_X_FORWARDED_FOR="203.0.113.5, 127.0.0.1")
    assert get_client_ip(trusted) == "203.0.113.5"

    def _write(i: int) -> None:
        record_audit(action=f"concurrent_test_{i}", details={"idx": i})

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(_write, range(12)))

    valid, count, _msg = verify_audit_chain()
    assert valid is True
    assert count >= 12


@pytest.mark.django_db
def test_admin_create_user_integrity_error_returns_409_cleanly() -> None:
    admin, _ = create_mfa_admin(username="adm_race_test", password="StrongAdm!2026")
    client = APIClient()
    client.force_authenticate(user=admin)
    payload = {
        "username": "FAC9090",
        "registration_number": "FAC9090",
        "full_name": "Faculty Race Tester",
        "department": "CSE",
        "role": UserRole.FACULTY,
    }
    first = client.post("/api/admin/users/", payload, format="json")
    assert first.status_code == 201

    duplicate = client.post("/api/admin/users/", payload, format="json")
    assert duplicate.status_code == 409
    assert "already exists" in duplicate.json().get("detail", "").lower()

    race_payload = {
        "username": "FAC9091",
        "registration_number": "FAC9091",
        "full_name": "Faculty Race Concurrent",
        "department": "CSE",
        "role": UserRole.FACULTY,
    }
    with patch(
        "apps.accounts.views.User.objects.create_user",
        side_effect=IntegrityError("duplicate key value violates unique constraint"),
    ):
        raced = client.post("/api/admin/users/", race_payload, format="json")
    assert raced.status_code == 409
    assert "already exists" in raced.json().get("detail", "").lower()
    # Transaction remains healthy after handled IntegrityError savepoint rollback
    assert User.objects.filter(username="FAC9090").exists()


@pytest.mark.django_db
def test_password_reset_decision_executes_without_nullable_outer_join_under_for_update() -> None:
    from django.db import connection
    from django.db.models.query import QuerySet
    from django.test.utils import CaptureQueriesContext

    admin, totp_secret = create_mfa_admin(username="adm_pw_dec", password="StrongAdm!2026")
    fac = User.objects.create_user(
        username="FAC_PW_DEC",
        password="StrongFac!2026",
        role=UserRole.FACULTY,
        registration_number="FAC_PW_DEC",
        full_name="Faculty Reset Decision",
        department="CSE",
    )
    pr = PasswordResetRequest.objects.create(user=fac, requested_identifier="FAC_PW_DEC")

    client = APIClient()
    client.force_authenticate(user=admin)
    reauth_with_totp(client, "StrongAdm!2026", totp_secret)

    # Verify the queryset query inside AdminPasswordResetDecisionView has no nullable select_related outer join
    real_filter = PasswordResetRequest.objects.filter
    captured_lock_querysets: list[QuerySet] = []

    def _spy_filter(*args, **kwargs):
        qs = real_filter(*args, **kwargs)
        if kwargs.get("id") == pr.id:
            captured_lock_querysets.append(qs)
        return qs

    with (
        CaptureQueriesContext(connection) as ctx,
        patch.object(PasswordResetRequest.objects, "filter", side_effect=_spy_filter),
    ):
        resp = client.post(
            f"/api/admin/password-reset-requests/{pr.id}/decision/",
            {"decision": "approve"},
            format="json",
        )
    assert resp.status_code == 200
    token = resp.json().get("reset_token")
    assert token

    lock_queries = [
        q["sql"]
        for q in ctx.captured_queries
        if "accounts_passwordresetrequest" in q["sql"] and "WHERE" in q["sql"] and q["sql"].lstrip().upper().startswith("SELECT")
    ]
    assert lock_queries
    assert all("LEFT OUTER JOIN" not in sql.upper() and "JOIN" not in sql.upper() for sql in lock_queries)
    assert captured_lock_querysets and not captured_lock_querysets[0].query.select_related

    # Complete the full token-confirm flow end-to-end as well
    anon = APIClient()
    confirm = anon.post(
        "/api/auth/reset-password/",
        {"token": token, "new_password": "BrandNewFac!2026"},
        format="json",
    )
    assert confirm.status_code == 200
    fac.refresh_from_db()
    assert fac.check_password("BrandNewFac!2026")
