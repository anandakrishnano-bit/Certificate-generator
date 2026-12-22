"""Comprehensive security, access-control, privacy, crypto, and input-validation regression tests."""

from __future__ import annotations

import hashlib
import hmac
import io
import json
import sys
import zipfile
from datetime import timedelta
from pathlib import Path

import openpyxl
import pyotp
import pytest
from django.conf import settings
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import (
    FacultyPermission,
    PasswordResetRequest,
    PasswordResetToken,
    User,
    UserRole,
)
from apps.audit.services import get_client_ip
from apps.certificates.models import (
    CertificateRequest,
    CertificateTemplate,
    CertificateType,
    Event,
    IssuedCertificate,
    QuestionDefinition,
    RequestAttachment,
    RequestStatus,
)
from apps.certificates.pdf_service import generate_certificate_for_request
from apps.masterdata.models import (
    CertificateField,
    FieldCategory,
    FieldDataType,
    MasterWorkbook,
    StudentMasterRecord,
)
_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from config.exceptions import safe_error_message
from local_connector.index_engine import LocalExcelIndex
from local_connector.server import ConnectorSecurityState, make_connector_handler
from tests.helpers import create_mfa_admin
from tests.test_security_and_workflow_requirements import _pdf_template_bytes as _make_sample_pdf_bytes


def _reauth_admin(client: APIClient, password: str, totp_secret: str) -> None:
    res = client.post(
        "/api/auth/reauthenticate/",
        {"password": password, "totp_code": pyotp.TOTP(totp_secret).now()},
        format="json",
    )
    assert res.status_code == 200


@pytest.mark.django_db
def test_proxy_spoofing_lan_guard_and_health_redaction() -> None:
    rf = RequestFactory()
    spoof_cf = rf.get(
        "/api/admin/server-ops/telemetry/",
        REMOTE_ADDR="198.51.100.44",
        HTTP_CF_CONNECTING_IP="127.0.0.1",
        HTTP_X_FORWARDED_FOR="10.0.0.2",
    )
    assert get_client_ip(spoof_cf) == "198.51.100.44"

    admin, _ = create_mfa_admin("audit_lan_adm", "StrongAdm!2026")
    c_adm = APIClient()
    c_adm.force_authenticate(user=admin)
    lan_res = c_adm.get(
        "/api/admin/server-ops/telemetry/",
        REMOTE_ADDR="198.51.100.44",
        HTTP_CF_CONNECTING_IP="127.0.0.1",
    )
    assert lan_res.status_code == 403

    anon = APIClient()
    h_anon = anon.get("/api/health/")
    assert h_anon.status_code == 200
    assert "disk_free_mb" not in h_anon.json()
    assert "queued_jobs" not in h_anon.json()

    h_adm = c_adm.get("/api/health/")
    assert h_adm.status_code == 200
    assert "disk_free_mb" in h_adm.json()
    assert "queued_jobs" in h_adm.json()


@pytest.mark.django_db
def test_strict_bool_last_admin_guard_and_password_reset_lock() -> None:
    adm1, sec1 = create_mfa_admin("adm_one", "StrongAdm!2026")
    fac = User.objects.create_user(
        username="fac_suspended",
        password="StrongPassword!1",
        role=UserRole.FACULTY,
        is_active=True,
        is_suspended=True,
    )
    c_adm = APIClient()
    c_adm.force_authenticate(user=adm1)
    _reauth_admin(c_adm, "StrongAdm!2026", sec1)

    # Numeric 0 and string 'false' must NOT bypass self / last-admin protection
    assert c_adm.patch(f"/api/admin/users/{adm1.id}/", {"is_active": 0}, format="json").status_code == 400
    assert c_adm.patch(f"/api/admin/users/{adm1.id}/", {"is_active": "false"}, format="json").status_code == 400
    assert c_adm.patch(f"/api/admin/users/{adm1.id}/", {"is_active": "invalid"}, format="json").status_code == 400

    # Suspended user cannot confirm a password reset token
    tok = PasswordResetToken.objects.create(
        user=fac,
        token_hash=hashlib.sha256(b"tok-suspended-test").hexdigest(),
        expires_at=timezone.now() + timedelta(minutes=15),
    )
    anon = APIClient()
    res = anon.post(
        "/api/auth/reset-password/",
        {"token": "tok-suspended-test", "new_password": "AnotherStrongPassword!99"},
        format="json",
    )
    assert res.status_code == 400
    assert tok.used_at is None


@pytest.mark.django_db
def test_encrypted_attachment_scope_bfla_and_field_visibility_controls() -> None:
    admin, sec = create_mfa_admin("adm_scope", "StrongAdm!2026")
    cat, _ = FieldCategory.objects.get_or_create(slug="sec-cat", defaults={"name": "Sec Cat", "display_order": 1})
    f_vis = CertificateField.objects.create(
        key="PUBLIC_COURSE", label="Course", category=cat, visible_to_student=True, visible_to_faculty=True
    )
    f_adm_only = CertificateField.objects.create(
        key="INTERNAL_REMARK", label="Internal Remark", category=cat, visible_to_student=False, visible_to_faculty=False, source_column="Secret"
    )

    stu_cse = User.objects.create_user(
        username="2026CSE01",
        registration_number="2026CSE01",
        password="Password123!",
        role=UserRole.STUDENT,
        full_name="Meera Patel",
        department="CSE",
        is_active=True,
    )
    StudentMasterRecord.objects.create(
        registration_number="2026CSE01",
        full_name="Meera Patel",
        department="CSE",
        values_by_field_id={str(f_vis.id): "B.Tech CSE", str(f_adm_only.id): "Admin Confidential"},
    )
    StudentMasterRecord.objects.create(
        registration_number="2026MECH01",
        full_name="Rohan Das",
        department="MECH",
        values_by_field_id={str(f_vis.id): "B.Tech MECH"},
    )

    fac_cse = User.objects.create_user(
        username="fac_cse", password="StrongPassword!1", role=UserRole.FACULTY, department="CSE", is_active=True
    )
    FacultyPermission.objects.create(
        faculty=fac_cse,
        can_view_requests=True,
        can_request_batch_verification=True,
        allowed_departments=["CSE"],
        allowed_view_field_keys=["REGISTER_NUMBER", "STUDENT_NAME", "INTERNAL_REMARK", "PUBLIC_COURSE"],
    )

    ev = Event.objects.create(name="Convocation 2026", department="CSE")
    ct_disabled = CertificateType.objects.create(name="Disabled Type", is_enabled=False, event=ev)
    ct_cse = CertificateType.objects.create(name="CSE Merit", is_enabled=True, allowed_departments=["CSE"], event=ev)
    q1 = QuestionDefinition.objects.create(
        certificate_type=ct_cse,
        order=1,
        question_text="Minimum score confirmation",
        answer_type="text",
        eligibility_rule_json={"expected_answer": "SECRET_PASS_WORD", "on_fail": "block"},
    )

    c_stu = APIClient()
    c_stu.force_authenticate(user=stu_cse)

    # Students blocked from admin listing endpoints and disabled types
    assert c_stu.get("/api/admin/events/").status_code == 403
    assert c_stu.get("/api/admin/certificate-types/").status_code == 403
    assert c_stu.get("/api/admin/field-categories/").status_code == 403
    assert c_stu.get(f"/api/student/certificate-types/{ct_disabled.id}/questions/").status_code == 404

    # Hidden admin fields & internal workbook columns stripped for Students
    prof = c_stu.get("/api/student/profile/").json()
    assert "INTERNAL_REMARK" not in {f["key"] for f in prof["fields"]}
    stu_fields = c_stu.get("/api/admin/fields/").json()["results"]
    assert all(f["key"] != "INTERNAL_REMARK" for f in stu_fields)
    assert all("source_column" not in f and "source_workbook_id" not in f for f in stu_fields)

    # Expected eligibility secret must not leak on failure
    bad_req = c_stu.post(
        "/api/student/requests/",
        {"certificate_type_id": str(ct_cse.id), "answers": [{"question_id": str(q1.id), "order": 1, "answer": "wrong"}]},
        format="json",
    )
    assert bad_req.status_code == 400
    assert "SECRET_PASS_WORD" not in bad_req.json()["detail"]

    ok_req = c_stu.post(
        "/api/student/requests/",
        {"certificate_type_id": str(ct_cse.id), "answers": [{"question_id": str(q1.id), "order": 1, "answer": "SECRET_PASS_WORD"}]},
        format="json",
    )
    assert ok_req.status_code == 201
    req_id = ok_req.json()["request"]["id"]

    # Attachment is encrypted at rest and Content-Disposition / MIME are sanitized
    pdf_upload = SimpleUploadedFile('evil";name.pdf', _make_sample_pdf_bytes(), content_type="text/html")
    att_res = c_stu.post(f"/api/student/requests/{req_id}/attachments/", {"file": pdf_upload}, format="multipart")
    assert att_res.status_code == 201
    att = RequestAttachment.objects.get(id=att_res.json()["id"])
    assert att.content_type == "application/pdf"
    disk_bytes = (settings.PRIVATE_STORAGE_ROOT / "attachments" / att.storage_name).read_bytes()
    assert not disk_bytes.startswith(b"%PDF-")

    dl_stu = c_stu.get(f"/api/attachments/{att.id}/download/")
    assert dl_stu.status_code == 200
    assert dl_stu.content.startswith(b"%PDF-")
    assert ";" not in dl_stu["Content-Disposition"].split("filename=")[1]

    # Closed requests reject further uploads
    CertificateRequest.objects.filter(id=req_id).update(status=RequestStatus.ISSUED)
    assert c_stu.post(f"/api/student/requests/{req_id}/attachments/", {"file": pdf_upload}, format="multipart").status_code == 409

    # Cross-department batch verification blocked, and visible_to_faculty=False hidden from Faculty report
    c_fac = APIClient()
    c_fac.force_authenticate(user=fac_cse)
    assert c_fac.post("/api/faculty/record-verifications/", {"scope_type": "GROUP", "register_numbers": ["2026MECH01"]}, format="json").status_code == 403

    QuestionDefinition.objects.create(
        certificate_type=ct_cse, order=2, question_text="Check Admin Field", mapped_field_key="INTERNAL_REMARK"
    )
    ver_det = c_fac.get(f"/api/faculty/requests/{req_id}/").json()["request"]["verification_report"]
    assert "Admin Confidential" not in json.dumps(ver_det)


@pytest.mark.django_db
def test_formula_injection_ssrf_zip_bomb_and_revoked_reissue_guards(tmp_path) -> None:
    admin, sec = create_mfa_admin("adm_hard", "StrongAdm!2026")
    c_adm = APIClient()
    c_adm.force_authenticate(user=admin)

    # SSRF validation on connector_url
    ssrf_resp = c_adm.put("/api/admin/connector/", {"connector_url": "http://169.254.169.254/latest/meta-data"}, format="json")
    assert ssrf_resp.status_code == 400
    scheme_resp = c_adm.put("/api/admin/connector/", {"connector_url": "file:///etc/passwd"}, format="json")
    assert scheme_resp.status_code == 400

    # Strict boolean parsing prevents 'false' string bypass in wipe switch
    wipe_resp = c_adm.post(
        "/api/admin/master-records/wipe-all/",
        {"dry_run": "false", "confirm_phrase": "WIPE ALL DATA", "reason": "test"},
        format="json",
    )
    assert wipe_resp.status_code == 403  # Treated as dry_run=False -> requires explicit reauth

    # Formula injection neutralization on Master Record Excel export
    StudentMasterRecord.objects.create(
        registration_number="=1+1",
        full_name="+CMD('calc')",
        department="-SUM(1,2)",
    )
    exp = c_adm.get("/api/admin/export-records/")
    assert exp.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(exp.content))
    ws = wb.active
    vals = [cell.value for cell in ws[2]]
    assert vals[0] == "'=1+1"
    assert vals[1] == "'+CMD('calc')"
    assert vals[2] == "'-SUM(1,2)"

    # ZIP bomb entry count guard on Excel upload
    zbuf = io.BytesIO()
    with zipfile.ZipFile(zbuf, "w") as zf:
        for i in range(520):
            zf.writestr(f"entry_{i}.xml", "<xml/>")
    bomb_resp = c_adm.post(
        "/api/admin/workbooks/",
        {"file": SimpleUploadedFile("bomb.xlsx", zbuf.getvalue())},
        format="multipart",
    )
    assert bomb_resp.status_code == 400

    # Exception sanitizer blocks JSONDecodeError and single-backslash Windows paths
    try:
        json.loads("bad")
    except ValueError as jexc:
        assert "Please check your input" in safe_error_message(jexc)
    assert "Please check your input" in safe_error_message(ValueError(r"Error at C:\Users\secret.key"))

    # Revoked certificate refuses non-reissue return
    stu = User.objects.create_user(username="S_REV1", registration_number="S_REV1", password="Password123!", role=UserRole.STUDENT)
    StudentMasterRecord.objects.create(registration_number="S_REV1", full_name="Revoked Student", department="CSE")
    tpl = CertificateTemplate.objects.create(
        name="Rev Tpl", original_filename="rev.pdf", storage_name="nonexistent.pdf", placeholders_json=[]
    )
    ct = CertificateType.objects.create(name="Rev Cert", template=tpl)
    req = CertificateRequest.objects.create(reference_number="REQ-REV-1", student=stu, certificate_type=ct, status=RequestStatus.APPROVED)
    IssuedCertificate.objects.create(
        request=req, student=stu, certificate_type=ct, certificate_number="CERT-REV-1", serial_number=1, storage_name="missing.enc", is_revoked=True
    )
    with pytest.raises(ValueError, match="revoked"):
        generate_certificate_for_request(req, admin, reissue=False)


def test_local_connector_pre_hmac_nonce_rejection(tmp_path) -> None:
    xl = tmp_path / "m.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Register Number", "Student Name", "Department"])
    ws.append(["R1", "Test One", "CSE"])
    wb.save(xl)
    idx = LocalExcelIndex(xl)
    idx.rebuild_index()

    state = ConnectorSecurityState(device_id="dev_1", shared_secret="s3cr3t", max_batch_size=10)
    from http.server import HTTPServer
    import threading
    import urllib.request

    srv = HTTPServer(("127.0.0.1", 0), make_connector_handler(idx, state))
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        body = b'{"register_numbers":["R1"],"allowed_fields":["STUDENT_NAME"]}'
        ts = str(int(timezone.now().timestamp()))
        nonce = "fixed_nonce_abc"
        # Invalid signature MUST NOT pollute state._nonces
        bad_req = urllib.request.Request(
            f"http://127.0.0.1:{port}/v1/lookup",
            data=body,
            headers={
                "Content-Type": "application/json",
                "X-Device-Id": "dev_1",
                "X-Timestamp": ts,
                "X-Nonce": nonce,
                "X-Signature": "deadbeef",
            },
            method="POST",
        )
        with pytest.raises(Exception):
            urllib.request.urlopen(bad_req, timeout=3)
        assert nonce not in state._nonces
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.mark.django_db
def test_recreated_and_shadowed_faculty_admin_login_succeeds() -> None:
    admin, sec = create_mfa_admin("adm_creator", "StrongAdm!2026")
    c_adm = APIClient()
    c_adm.force_authenticate(user=admin)

    # 1. Create Faculty -> login -> soft delete -> recreate same ID -> login succeeds (not shadowed by deleted reg_no)
    c1 = c_adm.post(
        "/api/admin/users/",
        {
            "role": "FACULTY",
            "registration_number": "FAC_REUSE_1",
            "username": "FAC_REUSE_1",
            "full_name": "Original Faculty",
            "department": "CSE",
            "password": "FirstPassword!2026",
        },
        format="json",
    )
    assert c1.status_code == 201
    fac1_id = c1.json()["user"]["id"]

    assert APIClient().post(
        "/api/auth/login/",
        {"identifier": "FAC_REUSE_1", "password": "FirstPassword!2026", "portal": "FACULTY"},
        format="json",
    ).status_code == 200

    _reauth_admin(c_adm, "StrongAdm!2026", sec)
    assert c_adm.delete(f"/api/admin/users/{fac1_id}/").status_code == 200

    c2 = c_adm.post(
        "/api/admin/users/",
        {
            "role": "FACULTY",
            "registration_number": "FAC_REUSE_1",
            "username": "FAC_REUSE_1",
            "full_name": "Recreated Faculty",
            "department": "CSE",
            "password": "SecondPassword!2026",
        },
        format="json",
    )
    assert c2.status_code == 201

    login_recreated = APIClient().post(
        "/api/auth/login/",
        {"identifier": "FAC_REUSE_1", "password": "SecondPassword!2026", "portal": "FACULTY"},
        format="json",
    )
    assert login_recreated.status_code == 200
    assert login_recreated.json()["user"]["full_name"] == "Recreated Faculty"

    # Old password fails even if active user recreated
    assert APIClient().post(
        "/api/auth/login/",
        {"identifier": "FAC_REUSE_1", "password": "FirstPassword!2026", "portal": "FACULTY"},
        format="json",
    ).status_code == 401

    # 2. Brand-new Admin created with explicit password AND auto-generated OTP password can log in immediately
    adm_new = c_adm.post(
        "/api/admin/users/",
        {
            "role": "ADMIN",
            "registration_number": "ADM_NEW_2",
            "username": "ADM_NEW_2",
            "full_name": "Second Admin",
            "department": "ADMIN",
            "password": "AdminTwoPass!2026",
        },
        format="json",
    )
    assert adm_new.status_code == 201
    c_new_adm = APIClient()
    adm_login = c_new_adm.post(
        "/api/auth/login/",
        {"identifier": "ADM_NEW_2", "password": "AdminTwoPass!2026", "portal": "ADMIN"},
        format="json",
    )
    assert adm_login.status_code == 200
    assert adm_login.json()["mfa_enrollment_required"] is True

    # Soft delete and recreate Admin with same ID + generated one-time password (session still holds recent reauth < 300s)
    assert c_adm.delete(f"/api/admin/users/{adm_new.json()['user']['id']}/").status_code == 200
    adm_otp_create = c_adm.post(
        "/api/admin/users/",
        {
            "role": "ADMIN",
            "registration_number": "ADM_NEW_2",
            "username": "ADM_NEW_2",
            "full_name": "Second Admin Reborn",
            "department": "ADMIN",
        },
        format="json",
    )
    assert adm_otp_create.status_code == 201
    otp_pw = adm_otp_create.json()["one_time_password"]
    reborn_login = APIClient().post(
        "/api/auth/login/",
        {"identifier": "ADM_NEW_2", "password": otp_pw, "portal": "ADMIN"},
        format="json",
    )
    assert reborn_login.status_code == 200
    assert reborn_login.json()["user"]["must_change_password"] is True
    assert reborn_login.json()["user"]["full_name"] == "Second Admin Reborn"


@pytest.mark.django_db
def test_server_ops_privilege_isolation_and_helper_boundaries(tmp_path, monkeypatch) -> None:
    import inspect
    from types import SimpleNamespace
    from apps.audit import server_ops
    from deploy.home_server.unicert_ops_helper import handle_ops_request

    # 1. Web process never invokes privileged elevation in server_ops.py and systemd unit isolates privileges
    src = inspect.getsource(server_ops)
    assert "sudo" not in src.lower()

    web_unit = (_REPO_ROOT / "deploy" / "systemd" / "unicert-web.service").read_text(encoding="utf-8")
    assert "NoNewPrivileges=true" in web_unit
    assert "ProtectSystem=strict" in web_unit
    assert "ProtectHome=true" in web_unit
    assert "CapabilityBoundingSet=" in web_unit

    setup_sh = (_REPO_ROOT / "deploy" / "home_server" / "setup_home_server.sh").read_text(encoding="utf-8")
    assert "NOPASSWD:" not in setup_sh
    assert "rm -f /etc/sudoers.d/unicert-ops" in setup_sh
    assert "unicert-ops.socket" in setup_sh

    # 2. Privileged helper strictly validates actions, device paths, and independent ALLOW_WEB_POWER_OPS file flag
    env_file = tmp_path / "unicert.env"
    env_file.write_text("ALLOW_WEB_POWER_OPS=false\n", encoding="utf-8")

    calls: list[list[str]] = []

    def _fake_runner(cmd, **kwargs):
        assert kwargs.get("shell") is False
        calls.append(cmd)
        return SimpleNamespace(returncode=0, stdout="SMART overall-health self-assessment test result: PASSED", stderr="")

    assert handle_ops_request({"op": "control", "action": "arbitrary_cmd"}, env_file=env_file, runner=_fake_runner)["ok"] is False
    assert handle_ops_request({"op": "smartctl", "device": "/dev/sda1; rm -rf /"}, env_file=env_file, runner=_fake_runner)["ok"] is False
    assert handle_ops_request({"op": "smartctl", "device": "/etc/passwd"}, env_file=env_file, runner=_fake_runner)["ok"] is False

    # Even if compromised caller spoofs allow_host_power=True, root env file blocks reboot/poweroff
    power_blocked = handle_ops_request(
        {"op": "control", "action": "reboot", "allow_host_power": True},
        env_file=env_file,
        runner=_fake_runner,
    )
    assert power_blocked["ok"] is False
    assert calls == []

    # Allowed SMART probe & service restart execute shell=False
    smart_ok = handle_ops_request({"op": "smartctl", "device": "/dev/sda"}, env_file=env_file, runner=_fake_runner)
    assert smart_ok["ok"] is True and smart_ok["smart_status"] == "PASSED"
    svc_ok = handle_ops_request({"op": "control", "action": "restart_worker"}, env_file=env_file, runner=_fake_runner)
    assert svc_ok["ok"] is True
    assert calls[-1] == ["/bin/systemctl", "restart", "unicert-worker"]

    # 3. Online vs LAN Admin endpoints strictly enforce RBAC, re-auth, and action scope
    admin, sec = create_mfa_admin("ops_priv_adm", "StrongAdm!2026")
    c_adm = APIClient()
    c_adm.force_authenticate(user=admin)

    # Without explicit re-auth, even non-critical LAN control reload_nginx is blocked (403)
    no_reauth = c_adm.post(
        "/api/admin/server-ops/control/",
        {"action": "reload_nginx"},
        format="json",
        REMOTE_ADDR="127.0.0.1",
    )
    assert no_reauth.status_code == 403
    assert no_reauth.json().get("reauth_required") is True

    # Online endpoint never permits host/nginx/db/stop actions even when reauthenticated
    _reauth_admin(c_adm, "StrongAdm!2026", sec)
    for forbidden in ("stop_worker", "reload_nginx", "restart_db", "reboot", "poweroff"):
        r_forbid = c_adm.post("/api/admin/app-services/", {"action": forbidden}, format="json")
        assert r_forbid.status_code == 403

    monkeypatch.setattr(server_ops, "_send_ops_helper_command", lambda payload, timeout=15.0: {"ok": True, "detail": "ok"})
    ok_lan = c_adm.post(
        "/api/admin/server-ops/control/",
        {"action": "reload_nginx"},
        format="json",
        REMOTE_ADDR="127.0.0.1",
    )
    assert ok_lan.status_code == 200

    # Critical actions require CONFIRM and host power respects ALLOW_WEB_POWER_OPS=False
    need_confirm = c_adm.post(
        "/api/admin/server-ops/control/",
        {"action": "reboot"},
        format="json",
        REMOTE_ADDR="127.0.0.1",
    )
    assert need_confirm.status_code == 400
    no_power_env = c_adm.post(
        "/api/admin/server-ops/control/",
        {"action": "reboot", "confirm": "CONFIRM"},
        format="json",
        REMOTE_ADDR="127.0.0.1",
    )
    assert no_power_env.status_code == 400
    assert "disabled" in no_power_env.json()["detail"].lower()


@pytest.mark.django_db
def test_privacy_notice_config_validation_and_legacy_attachment_migration() -> None:
    import hashlib
    from io import StringIO
    from django.core.management import call_command
    from apps.accounts.storage_backend import private_storage
    from apps.masterdata.models import PortalConfiguration

    PortalConfiguration.objects.all().delete()
    anon = APIClient()

    # Blank by default when unconfigured
    ctx_clean = anon.get("/api/portal/context/")
    assert ctx_clean.status_code == 200
    assert ctx_clean.json()["privacy_notice"] is None

    admin, _ = create_mfa_admin("adm_privacy", "StrongAdm!2026")
    c_adm = APIClient()
    c_adm.force_authenticate(user=admin)

    # Reject unsafe URI schemes in privacy_notice_url
    bad_url = c_adm.put(
        "/api/admin/portal-config/",
        {"privacy_notice_url": "javascript:alert(1)"},
        format="json",
    )
    assert bad_url.status_code == 400

    # Valid institutional privacy metadata surfaces safely on /api/portal/context/
    ok_cfg = c_adm.put(
        "/api/admin/portal-config/",
        {
            "privacy_notice_text": "Processed strictly for official university certificate issuance.",
            "privacy_notice_url": "https://university.example.edu/privacy",
            "grievance_officer_name": "Registrar Data Officer",
            "grievance_officer_contact": "dpo@university.example.edu",
            "minor_consent_note": "Institutional policy required for applicants under 18.",
        },
        format="json",
    )
    assert ok_cfg.status_code == 200
    ctx_set = anon.get("/api/portal/context/").json()["privacy_notice"]
    assert ctx_set["officer_contact"] == "dpo@university.example.edu"
    assert ctx_set["url"] == "https://university.example.edu/privacy"

    # Legacy unencrypted .bin attachment migration with --dry-run and live encryption verification
    stu = User.objects.create_user(
        username="2026ATT1", registration_number="2026ATT1", password="Password123!", role=UserRole.STUDENT
    )
    ev = Event.objects.create(name="Annual Day", department="CSE")
    ct = CertificateType.objects.create(name="Legacy Migration Test", is_enabled=True, allowed_departments=["CSE"], event=ev)
    req = CertificateRequest.objects.create(reference_number="REQ-MIG-1", student=stu, certificate_type=ct)

    sample_pdf = _make_sample_pdf_bytes()
    expected_sha = hashlib.sha256(sample_pdf).hexdigest()
    legacy_sname = "legacy-plain.bin"
    private_storage.put_bytes(f"attachments/{legacy_sname}", sample_pdf)
    att = RequestAttachment.objects.create(
        request=req,
        original_filename="proof.pdf",
        storage_name=legacy_sname,
        content_type="application/pdf",
        size_bytes=len(sample_pdf),
    )

    out_dry = StringIO()
    call_command("migrate_legacy_attachments", "--dry-run", stdout=out_dry)
    dry_res = json.loads(out_dry.getvalue())
    assert dry_res["dry_run"] is True and dry_res["migrated"] == 1
    assert private_storage.get_bytes(f"attachments/{legacy_sname}").startswith(b"%PDF-")

    out_live = StringIO()
    call_command("migrate_legacy_attachments", stdout=out_live)
    live_res = json.loads(out_live.getvalue())
    assert live_res["dry_run"] is False and live_res["migrated"] == 1

    att.refresh_from_db()
    assert att.storage_name.endswith(".bin.enc")
    enc_disk = private_storage.get_bytes(f"attachments/{att.storage_name}")
    assert not enc_disk.startswith(b"%PDF-")

    # Old plaintext blob removed cleanly; download still returns exact original PDF bytes
    with pytest.raises(FileNotFoundError):
        private_storage.get_bytes(f"attachments/{legacy_sname}")

    c_stu = APIClient()
    c_stu.force_authenticate(user=stu)
    dl = c_stu.get(f"/api/attachments/{att.id}/download/")
    assert dl.status_code == 200
    assert hashlib.sha256(dl.content).hexdigest() == expected_sha

    # Sensitive newly discovered Excel columns default hidden from Students & Faculty
    from apps.masterdata.excel_engine import import_and_discover_fields, store_encrypted_workbook

    wb_s = openpyxl.Workbook()
    ws_s = wb_s.active
    ws_s.append(["Register Number", "Student Name", "Department", "Admin Secret Note", "Project Title"])
    ws_s.append(["2026ATT1", "Att Student", "CSE", "HIDDEN_NOTE_VALUE", "Solar Rover"])
    bio = io.BytesIO()
    wb_s.save(bio)
    mw = store_encrypted_workbook(bio.getvalue(), "sens.xlsx", admin)
    import_and_discover_fields(mw, ws_s.title, actor=admin)

    sec_field = CertificateField.objects.get(key="ADMIN_SECRET_NOTE")
    assert sec_field.visible_to_student is False
    assert sec_field.visible_to_faculty is False
    assert sec_field.exportable is False
    # All newly imported columns default to hidden from Student Dashboard until Admin explicitly opts in
    assert CertificateField.objects.get(key="PROJECT_TITLE").visible_to_student is False


@pytest.mark.django_db
def test_login_10_consecutive_errors_lockout_unlock_and_multi_candidate_resolution() -> None:
    admin, sec = create_mfa_admin("adm_lock_boss", "StrongBoss!2026")
    c_adm = APIClient()
    c_adm.force_authenticate(user=admin)

    # 1. Faculty sharing registration_number with an active Student can still sign in cleanly
    StudentMasterRecord.objects.create(
        registration_number="SHARED_900",
        full_name="Shared Reg Student",
        department="CSE",
        email="shared900@example.edu",
    )
    User.objects.create_user(
        username="SHARED_900",
        registration_number="SHARED_900",
        role=UserRole.STUDENT,
        full_name="Shared Reg Student",
    )
    fac_res = c_adm.post(
        "/api/admin/users/",
        {
            "role": "FACULTY",
            "username": "fac_shared_900",
            "registration_number": "SHARED_900",
            "full_name": "Prof Shared",
            "department": "CSE",
            "password": "FacSharedPass!2026",
        },
        format="json",
    )
    assert fac_res.status_code == 201
    fac_id = fac_res.json()["user"]["id"]

    # Logging in via registration_number on /faculty resolves the Faculty user, never the Student shadow account
    assert (
        APIClient()
        .post("/api/auth/login/", {"identifier": "SHARED_900", "password": "FacSharedPass!2026", "portal": "FACULTY"}, format="json")
        .status_code
        == 200
    )

    # 2. 9 wrong attempts -> valid login succeeds and resets consecutive failure counter
    for _ in range(9):
        bad = APIClient().post(
            "/api/auth/login/",
            {"identifier": "fac_shared_900", "password": "WrongPassword!", "portal": "FACULTY"},
            format="json",
        )
        assert bad.status_code == 401
    ok_9 = APIClient().post(
        "/api/auth/login/",
        {"identifier": "fac_shared_900", "password": "FacSharedPass!2026", "portal": "FACULTY"},
        format="json",
    )
    assert ok_9.status_code == 200

    # Non-consecutive: 9 MORE failures after a success still stay under 10 consecutive errors
    for _ in range(9):
        bad2 = APIClient().post(
            "/api/auth/login/",
            {"identifier": "fac_shared_900", "password": "WrongPassword!", "portal": "FACULTY"},
            format="json",
        )
        assert bad2.status_code == 401

    # 10th consecutive failure locks out; 11th probe gets 429 even with valid password
    bad_10 = APIClient().post(
        "/api/auth/login/",
        {"identifier": "fac_shared_900", "password": "WrongPassword!", "portal": "FACULTY"},
        format="json",
    )
    assert bad_10.status_code == 401
    locked_11 = APIClient().post(
        "/api/auth/login/",
        {"identifier": "fac_shared_900", "password": "FacSharedPass!2026", "portal": "FACULTY"},
        format="json",
    )
    assert locked_11.status_code == 429

    # Admin unlock restores immediate sign-in
    _reauth_admin(c_adm, "StrongBoss!2026", sec)
    ul = c_adm.patch(f"/api/admin/users/{fac_id}/", {"unlock": True}, format="json")
    assert ul.status_code == 200
    assert ul.json()["user"]["is_locked"] is False
    assert (
        APIClient()
        .post("/api/auth/login/", {"identifier": "fac_shared_900", "password": "FacSharedPass!2026", "portal": "FACULTY"}, format="json")
        .status_code
        == 200
    )

    # 3. Student login enforces 10 consecutive errors threshold & resets on success (distinct student ID)
    StudentMasterRecord.objects.create(
        registration_number="STU_LOCK_10",
        full_name="Student Lockout Ten",
        department="CSE",
        email="stulock10@example.edu",
    )
    for _ in range(9):
        s_bad = APIClient().post(
            "/api/auth/student/initiate/",
            {"register_number": "STU_LOCK_10", "full_name": "Wrong Name"},
            format="json",
        )
        assert s_bad.status_code == 401
    s_ok = APIClient().post(
        "/api/auth/student/initiate/",
        {"register_number": "STU_LOCK_10", "full_name": "Student Lockout Ten"},
        format="json",
    )
    assert s_ok.status_code == 200
    for _ in range(10):
        assert (
            APIClient()
            .post("/api/auth/student/initiate/", {"register_number": "STU_LOCK_10", "full_name": "Wrong Name"}, format="json")
            .status_code
            == 401
        )
    assert (
        APIClient()
        .post("/api/auth/student/initiate/", {"register_number": "STU_LOCK_10", "full_name": "Student Lockout Ten"}, format="json")
        .status_code
        == 429
    )
