"""Comprehensive tests for Record Verification Viewer, Local Connector, Large Batch, Auth, Deletion & Student Login."""

from __future__ import annotations

import hashlib
import hmac
import io
import json
import sys
import threading
import time
import urllib.request
from pathlib import Path

import openpyxl
import pyotp
import pytest
from django.utils import timezone
from rest_framework.test import APIClient

# Ensure local_connector package at repo root is importable
_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from apps.accounts.crypto_utils import encrypt_text
from apps.accounts.models import FacultyPermission, PasswordResetRequest, User, UserRole, UserSession
from apps.certificates.models import CertificateRequest, CertificateType, QuestionDefinition, RequestStatus
from apps.masterdata.models import CertificateField, ConnectorDevice, FieldCategory, FieldDataType, LocalConnectorConfig, StudentMasterRecord
from local_connector.index_engine import LocalExcelIndex
from local_connector.server import ConnectorSecurityState, make_connector_handler
from http.server import ThreadingHTTPServer
from tests.helpers import create_mfa_admin


def _make_dummy_excel(path: Path, row_count: int = 520) -> str:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Students"
    ws.append(["Register Number", "Student Name", "Department", "Email", "Fees Paid", "Attendance"])
    # Special edge-case rows
    ws.append(["0023001", "Aarav   Kumar", "Mechanical", "aarav@kare.edu", "Yes", "85%"])
    ws.append(["23002", "José García-López अरुण", "CSE", "jose@kare.edu", "No", "92%"])
    ws.append(["23003", "Very Long Institutional Student Name Exceeding Standard Column Widths For Testing", "ECE", "long@kare.edu", "Yes", "78%"])
    # Duplicate register number
    ws.append(["23004", "Duplicate One", "CSE", "dup1@kare.edu", "Yes", "80%"])
    ws.append(["23004", "Duplicate Two", "CSE", "dup2@kare.edu", "No", "81%"])
    # Missing register number
    ws.append(["", "Missing Reg Student", "CSE", "noreg@kare.edu", "Yes", "90%"])
    for i in range(10, 10 + row_count):
        ws.append([f"24{i:05d}", f"Student {i}", "CSE" if i % 2 == 0 else "Mechanical", f"s{i}@kare.edu", "Yes", "88%"])
    wb.save(path)
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.django_db
def test_side_by_side_verification_viewer_and_mismatch_flagging(tmp_path) -> None:
    admin, _ = create_mfa_admin(username="adm_v", password="Password123!")
    faculty = User.objects.create_user(username="fac_v", password="Password123!", role=UserRole.FACULTY, full_name="Dr. Faculty", is_active=True)
    FacultyPermission.objects.create(faculty=faculty, can_view_requests=True, can_approve=True, can_reject=True, can_request_info=True)
    student = User.objects.create_user(
        username="0023001", password="Password123!", role=UserRole.STUDENT,
        registration_number="0023001", full_name="Aarav Kumar", department="Mechanical", is_active=True,
    )

    cat, _ = FieldCategory.objects.get_or_create(slug="student-info", defaults={"name": "Student Info", "display_order": 1})
    f_fees = CertificateField.objects.create(key="FEES_PAID", label="Fees Paid", category=cat, data_type=FieldDataType.BOOLEAN, visible_to_faculty=True)
    f_att = CertificateField.objects.create(key="ATTENDANCE", label="Attendance", category=cat, data_type=FieldDataType.TEXT, visible_to_faculty=True)
    f_reg = CertificateField.objects.create(key="REGISTER_NUMBER", label="Register Number", category=cat, data_type=FieldDataType.REGISTER_NUMBER, visible_to_faculty=True)
    f_dept = CertificateField.objects.create(key="DEPARTMENT", label="Department", category=cat, data_type=FieldDataType.TEXT, visible_to_faculty=True)
    f_name = CertificateField.objects.create(key="STUDENT_NAME", label="Student Name", category=cat, data_type=FieldDataType.TEXT, visible_to_faculty=True)

    StudentMasterRecord.objects.create(
        registration_number="0023001",
        full_name="Aarav Kumar",
        department="Mechanical",
        values_by_field_id={
            str(f_fees.id): "Yes",
            str(f_att.id): "85%",
            str(f_reg.id): "0023001",
            str(f_dept.id): "Mechanical",
            str(f_name.id): "Aarav Kumar",
        },
    )

    ct = CertificateType.objects.create(name="Bonafide Certificate", category="Academic")
    q1 = QuestionDefinition.objects.create(certificate_type=ct, order=1, question_text="Have you paid the required fees?", answer_type="yes_no", mapped_field_key="FEES_PAID")
    q2 = QuestionDefinition.objects.create(certificate_type=ct, order=2, question_text="Attendance percentage", answer_type="text", mapped_field_key="ATTENDANCE")
    q3 = QuestionDefinition.objects.create(certificate_type=ct, order=3, question_text="Additional information", answer_type="text", is_additional_info=True)
    q4 = QuestionDefinition.objects.create(
        certificate_type=ct, order=4, question_text="Hostel block", answer_type="text",
        conditional_rule_json={"depends_on_question_id": str(q1.id), "equals": "No"},
    )

    req_obj = CertificateRequest.objects.create(
        reference_number="REQ-SBS-001",
        student=student,
        certificate_type=ct,
        answers_json=[
            {"question_id": str(q1.id), "question_text": q1.question_text, "answer": "Yes"},
            {"question_id": str(q2.id), "question_text": q2.question_text, "answer": "90%"},
            {"question_id": str(q3.id), "question_text": q3.question_text, "answer": "Need for bank loan"},
        ],
    )

    client = APIClient()
    client.force_authenticate(user=faculty)
    resp = client.get(f"/api/faculty/requests/{req_obj.id}/")
    assert resp.status_code == 200
    vr = resp.json()["request"]["verification_report"]
    rows = {r["question"]: r for r in vr["sections"]["side_by_side_verification"]}
    assert rows["Register number"]["status"] == "MATCH"
    assert rows["Department"]["status"] == "MATCH"
    assert rows["Have you paid the required fees?"]["status"] == "MATCH"
    assert rows["Attendance percentage"]["status"] == "MISMATCH"
    assert rows["Additional information"]["status"] == "NOT_IN_DATABASE"
    assert rows["Hostel block"]["status"] == "NOT_APPLICABLE"

    # Faculty flags mismatch
    flag_resp = client.post(
        f"/api/faculty/requests/{req_obj.id}/decision/",
        {"decision": "flag_mismatch", "flag_reason": "Attendance differs from SIS"},
        format="json",
    )
    assert flag_resp.status_code == 200
    assert flag_resp.json()["request"]["mismatch_flagged"] is True


@pytest.mark.django_db
def test_local_connector_large_batch_privacy_and_offline_behavior(tmp_path) -> None:
    excel_path = tmp_path / "master_520.xlsx"
    before_sha = _make_dummy_excel(excel_path, row_count=520)

    index = LocalExcelIndex(excel_path)
    summary = index.rebuild_index()
    assert summary["valid_rows"] >= 520
    assert summary["duplicate_rows"] == 1
    assert summary["missing_reg_rows"] == 1
    # Original Excel file must remain completely untouched
    assert hashlib.sha256(excel_path.read_bytes()).hexdigest() == before_sha

    dev_id = "dev_test_01"
    secret = "super-secret-connector-key-12345"
    security = ConnectorSecurityState(device_id=dev_id, shared_secret=secret, max_batch_size=500)
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_connector_handler(index, security))
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()

    try:
        admin, _ = create_mfa_admin(username="adm_c", password="Password123!")
        fac = User.objects.create_user(username="fac_c", password="Password123!", role=UserRole.FACULTY, is_active=True)
        FacultyPermission.objects.create(
            faculty=fac,
            can_view_requests=True,
            can_approve=True,
            can_request_batch_verification=True,
            allowed_view_field_keys=["REGISTER_NUMBER", "STUDENT_NAME", "FEES_PAID"],
            max_batch_size=500,
        )
        cat, _ = FieldCategory.objects.get_or_create(slug="stu-c", defaults={"name": "Stu", "display_order": 1})
        for k, lbl in [("REGISTER_NUMBER", "Reg"), ("STUDENT_NAME", "Name"), ("FEES_PAID", "Fees"), ("ATTENDANCE", "Attendance")]:
            CertificateField.objects.get_or_create(key=k, defaults={"label": lbl, "category": cat, "visible_to_faculty": True})

        LocalConnectorConfig.objects.create(
            is_enabled=True,
            connector_url=f"http://127.0.0.1:{port}",
            max_batch_size=500,
            require_verification_for_approval=True,
        )
        ConnectorDevice.objects.create(
            name="Admin Laptop",
            device_id=dev_id,
            shared_secret_enc=encrypt_text(secret, f"connector:{dev_id}"),
            created_by=admin,
        )

        client = APIClient()
        client.force_authenticate(user=fac)

        # 1. Faculty cannot export master workbook
        exp_resp = client.get("/api/admin/export-records/")
        assert exp_resp.status_code == 403

        # 2. Batch of 500 students (including leading-zero, unicode, duplicate, missing)
        regs = ["0023001", "23002", "23004", "9999999"] + [f"24{i:05d}" for i in range(10, 506)]
        assert len(regs) == 500
        batch_resp = client.post(
            "/api/faculty/record-verifications/",
            {"scope_type": "GROUP", "register_numbers": regs},
            format="json",
        )
        assert batch_resp.status_code in (200, 202)
        if batch_resp.status_code == 202:
            bid = batch_resp.json()["batch_id"]
            for _ in range(30):
                st = client.get(f"/api/faculty/record-verifications/{bid}/").json()
                if st["status"] in ("COMPLETED", "PARTIAL", "FAILED", "UNAVAILABLE"):
                    break
                time.sleep(0.1)
        else:
            st = batch_resp.json()
        assert st["status"] in ("COMPLETED", "PARTIAL")
        assert st["total_count"] == 500
        assert st["matched_count"] >= 498
        # Verify per-field permission: ATTENDANCE was NOT in allowed_view_field_keys
        first_fields = st["results"][0]["fields"]
        assert "FEES_PAID" in first_fields
        assert "ATTENDANCE" not in first_fields

        # 3. Replay attack protection on connector directly
        ts = str(int(time.time()))
        nonce = "fixed_replay_nonce"
        body = b'{"register_numbers":["0023001"],"allowed_fields":["STUDENT_NAME"]}'
        canon = f"POST:/v1/lookup:{ts}:{nonce}:{hashlib.sha256(body).hexdigest()}".encode()
        sig = hmac.new(secret.encode(), canon, hashlib.sha256).hexdigest()
        hdrs = {"Content-Type": "application/json", "X-Device-Id": dev_id, "X-Timestamp": ts, "X-Nonce": nonce, "X-Signature": sig}
        req1 = urllib.request.Request(f"http://127.0.0.1:{port}/v1/lookup", data=body, headers=hdrs, method="POST")
        with urllib.request.urlopen(req1) as r1:
            assert r1.status == 200
        req2 = urllib.request.Request(f"http://127.0.0.1:{port}/v1/lookup", data=body, headers=hdrs, method="POST")
        with pytest.raises(urllib.error.HTTPError) as exc_info:
            urllib.request.urlopen(req2)
        assert exc_info.value.code == 409
    finally:
        server.shutdown()
        server.server_close()

    # 4. Connector now offline -> approval blocked, pending review allowed
    stu = User.objects.create_user(username="0023001", password="Password123!", role=UserRole.STUDENT, registration_number="0023001", is_active=True)
    ct = CertificateType.objects.create(name="Offline Test Cert", category="Academic")
    req_obj = CertificateRequest.objects.create(reference_number="REQ-OFF-1", student=stu, certificate_type=ct)

    client = APIClient()
    client.force_authenticate(user=fac)
    det = client.get(f"/api/faculty/requests/{req_obj.id}/").json()["request"]
    assert det["verification_report"]["connector_available"] is False

    app_resp = client.post(f"/api/faculty/requests/{req_obj.id}/decision/", {"decision": "approve"}, format="json")
    assert app_resp.status_code == 503

    save_resp = client.post(f"/api/faculty/requests/{req_obj.id}/decision/", {"decision": "save_remarks", "internal_notes": "Connector offline"}, format="json")
    assert save_resp.status_code == 200
    assert save_resp.json()["request"]["status"] == RequestStatus.UNDER_REVIEW


@pytest.mark.django_db
def test_faculty_forgot_password_admin_approval_and_account_deletion() -> None:
    admin, adm_sec = create_mfa_admin(username="adm_1", password="Password123!")
    mfa_secret = pyotp.random_base32()
    fac = User.objects.create_user(
        username="fac_reset", password="OldPassword123!", role=UserRole.FACULTY,
        email="fac_reset@kare.edu", full_name="Faculty Reset", is_active=True,
        mfa_enabled=True, mfa_secret_enc="",
    )
    fac.mfa_secret_enc = encrypt_text(mfa_secret, f"mfa:{fac.id}")
    fac.save()
    FacultyPermission.objects.create(faculty=fac)
    UserSession.objects.create(user=fac, session_key="sess_old_1", is_revoked=False)

    anon = APIClient()
    # Unknown account returns identical 200 message (no enumeration)
    r_unk = anon.post("/api/auth/forgot-password/", {"identifier": "nobody@kare.edu"}, format="json")
    r_ok = anon.post("/api/auth/forgot-password/", {"identifier": "fac_reset@kare.edu"}, format="json")
    assert r_unk.status_code == 200 and r_ok.status_code == 200
    assert r_unk.json()["detail"] == r_ok.json()["detail"]

    adm_client = APIClient()
    adm_client.force_authenticate(user=admin)
    pr_list = adm_client.get("/api/admin/password-reset-requests/?status=PENDING").json()["results"]
    assert len(pr_list) == 1
    pr_id = pr_list[0]["id"]

    # Explicit re-authentication required before password reset decision
    blocked_app = adm_client.post(f"/api/admin/password-reset-requests/{pr_id}/decision/", {"decision": "approve"}, format="json")
    assert blocked_app.status_code == 403
    assert blocked_app.json().get("reauth_required") is True

    app = adm_client.post(
        f"/api/admin/password-reset-requests/{pr_id}/decision/",
        {"decision": "approve", "current_password": "Password123!", "totp_code": pyotp.TOTP(adm_sec).now()},
        format="json",
    )
    assert app.status_code == 200
    token = app.json()["reset_token"]

    # Confirm reset
    res_confirm = anon.post("/api/auth/reset-password/", {"token": token, "new_password": "NewStrongPassword99!"}, format="json")
    assert res_confirm.status_code == 200
    # Token is single-use
    res_reuse = anon.post("/api/auth/reset-password/", {"token": token, "new_password": "AnotherPassword99!"}, format="json")
    assert res_reuse.status_code == 400
    # Old session revoked & MFA preserved
    assert UserSession.objects.get(session_key="sess_old_1").is_revoked is True
    fac.refresh_from_db()
    assert fac.mfa_enabled is True

    # Account deletion safeguards
    self_del = adm_client.delete(f"/api/admin/users/{admin.id}/")
    assert self_del.status_code == 400

    # Soft delete faculty and restore
    del_fac = adm_client.delete(f"/api/admin/users/{fac.id}/")
    assert del_fac.status_code == 200
    assert del_fac.json()["deletion_type"] == "soft"
    fac.refresh_from_db()
    assert fac.is_deleted is True and fac.is_active is False

    rest_fac = adm_client.post(f"/api/admin/users/{fac.id}/restore/")
    assert rest_fac.status_code == 200
    fac.refresh_from_db()
    assert fac.is_deleted is False and fac.is_active is True


@pytest.mark.django_db
def test_password_free_student_login_and_security() -> None:
    StudentMasterRecord.objects.create(
        registration_number="0099123",
        full_name="Ananya   Sharma",
        department="CSE",
        email="ananya@example.edu",
    )
    anon = APIClient()

    # Wrong name -> uniform 401
    bad = anon.post(
        "/api/auth/student/initiate/",
        {"register_number": "0099123", "full_name": "Wrong Name"},
        format="json",
    )
    assert bad.status_code == 401

    # Absent record -> same uniform 401
    absent = anon.post(
        "/api/auth/student/initiate/",
        {"register_number": "9999999", "full_name": "Nobody"},
        format="json",
    )
    assert absent.status_code == 401
    assert bad.json()["detail"] == absent.json()["detail"]

    # Valid reg (leading zero preserved) + normalized full name authenticates directly (no passcode/OTP)
    ok = anon.post(
        "/api/auth/student/initiate/",
        {
            "register_number": "0099123",
            "full_name": "ananya sharma",
        },
        format="json",
    )
    assert ok.status_code == 200
    assert ok.json()["user"]["registration_number"] == "0099123"
    assert ok.json()["user"]["role"] == "STUDENT"
    assert "otp_required" not in ok.json()

    # Staff/Admin account cannot authenticate through Student login endpoint (returns uniform 401 preventing enumeration)
    User.objects.create_user(username="FAC001", password="StrongPassword!1", role=UserRole.FACULTY)
    StudentMasterRecord.objects.create(registration_number="FAC001", full_name="Staff Account", department="CSE")
    staff_stu_attempt = anon.post("/api/auth/student/initiate/", {"register_number": "FAC001", "full_name": "Staff Account"}, format="json")
    assert staff_stu_attempt.status_code == 401
    assert staff_stu_attempt.json()["detail"] == absent.json()["detail"]

    # Enabling unconfigured Local Connector without URL & active paired device is rejected (never breaks student login with 503)
    adm, _ = create_mfa_admin(username="adm_conn_guard", password="Password123!")
    c_adm = APIClient()
    c_adm.force_authenticate(user=adm)
    bad_conn = c_adm.put("/api/admin/connector/", {"is_enabled": True}, format="json")
    assert bad_conn.status_code == 400
    assert LocalConnectorConfig.objects.filter(is_enabled=True).count() == 0
    still_ok = anon.post("/api/auth/student/initiate/", {"register_number": "0099123", "full_name": "ananya sharma"}, format="json")
    assert still_ok.status_code == 200
