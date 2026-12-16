"""Negative, security, concurrency, and migration tests covering all 8 security audit remediations."""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from unittest.mock import patch

import pyotp
import pytest
from django.core import mail
from django.core.management import call_command
from django.db import close_old_connections, connection
from django.db.migrations.executor import MigrationExecutor
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.crypto_utils import decrypt_text
from apps.accounts.models import FacultyPermission, User, UserRole, UserSession
from apps.accounts.storage_backend import private_storage
from apps.audit.models import AuditLog, Notification
from apps.audit.services import verify_audit_chain
from apps.certificates.jobs import claim_next_job, execute_job
from apps.certificates.models import (
    AnswerType,
    BackgroundJob,
    CertificateRequest,
    CertificateTemplate,
    CertificateType,
    Event,
    IssuedCertificate,
    JobStatus,
    QuestionDefinition,
)
from apps.masterdata.models import (
    CertificateField,
    FieldCategory,
    LocalConnectorConfig,
    MasterWorkbook,
    StudentMasterRecord,
)
from tests.helpers import create_mfa_admin, reauth_with_totp


@pytest.mark.django_db
def test_implicit_reauth_removed_across_login_pw_change_and_mfa_enable() -> None:
    admin = User.objects.create_user(
        username="adm_noreauth",
        password="InitialTemp!2026",
        role=UserRole.ADMIN,
        full_name="No Implicit Reauth Admin",
        is_active=True,
        must_change_password=True,
        mfa_enabled=False,
    )
    target_fac = User.objects.create_user(
        username="fac_target_pw",
        password="FacPassword!2026",
        role=UserRole.FACULTY,
        full_name="Target Faculty",
        is_active=True,
    )
    wb = MasterWorkbook.objects.create(
        original_filename="reauth_wb.xlsx",
        encrypted_storage_name="dummy_reauth_wb.bin",
        sha256_plaintext="a" * 64,
        uploaded_by=admin,
        is_deleted=True,
    )

    t0 = timezone.now()
    c_adm = APIClient()
    with patch("django.utils.timezone.now", return_value=t0):
        # 1. Login does not grant explicit reauth
        l_res = c_adm.post(
            "/api/auth/login/",
            {"identifier": "adm_noreauth", "password": "InitialTemp!2026", "portal": "ADMIN"},
            format="json",
        )
        assert l_res.status_code == 200

        # 2. Password change does not grant explicit reauth
        pw_res = c_adm.post(
            "/api/auth/change-password/",
            {"current_password": "InitialTemp!2026", "new_password": "RotatedStrong!2026"},
            format="json",
        )
        assert pw_res.status_code == 200

        # 3. MFA enable does not grant explicit reauth
        sec_res = c_adm.post("/api/auth/mfa/setup/", {}, format="json")
        assert sec_res.status_code == 200
        secret = sec_res.json()["secret"]
        en_res = c_adm.post(
            "/api/auth/mfa/enable/",
            {"code": pyotp.TOTP(secret).at(t0 - timedelta(seconds=30))},
            format="json",
        )
        assert en_res.status_code == 200
        backup_codes = en_res.json()["backup_codes"]

        # Without explicit ReauthenticateView, destructive admin ops must ALL return 403 reauth_required!
        assert c_adm.session.get("explicit_reauth_at") is None
        assert c_adm.session.get("reauth_at") is None

        for resp in (
            c_adm.patch(f"/api/admin/users/{target_fac.id}/", {"is_active": False}, format="json"),
            c_adm.delete(f"/api/admin/users/{target_fac.id}/?permanent=true"),
            c_adm.post(f"/api/admin/users/{target_fac.id}/reset-password/", {}, format="json"),
            c_adm.delete(
                f"/api/admin/workbooks/{wb.id}/?permanent=true",
                {"confirm_phrase": "PERMANENTLY DELETE"},
                format="json",
            ),
            c_adm.post(
                "/api/admin/master-records/lifecycle/",
                {
                    "operation": "permanent_delete",
                    "dry_run": False,
                    "confirm_phrase": "PERMANENTLY DELETE",
                    "filters": {"registration_numbers": ["NONE"]},
                },
                format="json",
            ),
            c_adm.post("/api/admin/backups/", {}, format="json"),
        ):
            assert resp.status_code == 403
            assert resp.json().get("reauth_required") is True

        # AdminResetPasswordIssueView can also be unlocked explicitly with a single-use backup code!
        reauth_bc = c_adm.post(
            "/api/auth/reauthenticate/",
            {"password": "RotatedStrong!2026", "backup_code": backup_codes[0]},
            format="json",
        )
        assert reauth_bc.status_code == 200
        assert c_adm.session.get("explicit_reauth_at") is not None

        reset_res = c_adm.post(f"/api/admin/users/{target_fac.id}/reset-password/", {}, format="json")
        assert reset_res.status_code == 200
        assert "reset_token" in reset_res.json()


@pytest.mark.django_db
def test_totp_replay_rejection_and_credential_endpoint_lockout() -> None:
    admin, secret = create_mfa_admin("adm_replay", "StrongAdm!2026")
    t0 = timezone.now()
    code_s = pyotp.TOTP(secret).at(t0)
    code_prev = pyotp.TOTP(secret).at(t0 - timedelta(seconds=30))
    code_next = pyotp.TOTP(secret).at(t0 + timedelta(seconds=30))

    c1 = APIClient()
    with patch("django.utils.timezone.now", return_value=t0):
        # First login using step S succeeds
        assert (
            c1.post(
                "/api/auth/login/",
                {"identifier": "adm_replay", "password": "StrongAdm!2026", "totp_code": code_s, "portal": "ADMIN"},
                format="json",
            ).status_code
            == 200
        )

        # Same step S replayed on LoginView -> rejected!
        replay_login = APIClient().post(
            "/api/auth/login/",
            {"identifier": "adm_replay", "password": "StrongAdm!2026", "totp_code": code_s, "portal": "ADMIN"},
            format="json",
        )
        assert replay_login.status_code == 401
        assert "already been used" in replay_login.json()["detail"]

        # Older step S-1 rejected cleanly because last_totp_step is S
        older_login = APIClient().post(
            "/api/auth/login/",
            {"identifier": "adm_replay", "password": "StrongAdm!2026", "totp_code": code_prev, "portal": "ADMIN"},
            format="json",
        )
        assert older_login.status_code == 401

        # Higher step S+1 on ReauthenticateView succeeds, then replaying S+1 fails!
        assert (
            c1.post(
                "/api/auth/reauthenticate/",
                {"password": "StrongAdm!2026", "totp_code": code_next},
                format="json",
            ).status_code
            == 200
        )
        replay_reauth = c1.post(
            "/api/auth/reauthenticate/",
            {"password": "StrongAdm!2026", "totp_code": code_next},
            format="json",
        )
        assert replay_reauth.status_code == 401
        assert "already been used" in replay_reauth.json()["detail"]

    # Brute-force lockout across ChangePasswordView -> ReauthenticateView -> MfaEnableView
    fac = User.objects.create_user(
        username="fac_lock",
        password="FacPassword!2026",
        role=UserRole.FACULTY,
        full_name="Lockout Faculty",
        is_active=True,
    )
    c_fac = APIClient()
    c_fac.force_authenticate(user=fac)
    for _ in range(5):
        r = c_fac.post(
            "/api/auth/change-password/",
            {"current_password": "WrongPassword!", "new_password": "NewPassword!2026"},
            format="json",
        )
        assert r.status_code == 400
    assert (
        c_fac.post(
            "/api/auth/change-password/",
            {"current_password": "FacPassword!2026", "new_password": "NewPassword!2026"},
            format="json",
        ).status_code
        == 429
    )

    # Clear lock and test MfaEnableView + ReauthenticateView lockout
    fac.failed_login_attempts = 0
    fac.locked_until = None
    fac.save(update_fields=["failed_login_attempts", "locked_until"])
    assert c_fac.post("/api/auth/mfa/setup/", {}, format="json").status_code == 200
    for _ in range(5):
        assert c_fac.post("/api/auth/mfa/enable/", {"code": "000000"}, format="json").status_code == 400
    assert c_fac.post("/api/auth/mfa/enable/", {"code": "000000"}, format="json").status_code == 429
    assert c_fac.post("/api/auth/reauthenticate/", {"password": "Wrong"}, format="json").status_code == 429


@pytest.mark.django_db(transaction=True)
def test_concurrent_totp_login_accepts_only_once() -> None:
    admin, secret = create_mfa_admin("adm_conc_totp", "StrongAdm!2026")
    t0 = timezone.now()
    code = pyotp.TOTP(secret).at(t0)

    def _attempt(_idx: int) -> int:
        try:
            with patch("django.utils.timezone.now", return_value=t0):
                cl = APIClient()
                res = cl.post(
                    "/api/auth/login/",
                    {"identifier": "adm_conc_totp", "password": "StrongAdm!2026", "totp_code": code, "portal": "ADMIN"},
                    format="json",
                )
                return res.status_code
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=4) as pool:
        statuses = list(pool.map(_attempt, range(4)))

    assert statuses.count(200) == 1
    assert all(s in (200, 401) for s in statuses)


@pytest.mark.django_db(transaction=True)
def test_last_admin_self_demotion_blocked_and_concurrent_atomicity() -> None:
    adm1, _sec1 = create_mfa_admin("adm_last_1", "StrongAdm!2026")
    adm2, _sec2 = create_mfa_admin("adm_last_2", "StrongAdm!2026")

    def _client_with_reauth(user: User) -> APIClient:
        cl = APIClient()
        cl.force_authenticate(user=user)
        sess = cl.session
        sess["mfa_verified"] = True
        sess["explicit_reauth_at"] = timezone.now().timestamp()
        sess.save()
        return cl

    c1 = _client_with_reauth(adm1)
    # Self-demotion, self-deactivation, self-suspension, self-deletion blocked
    assert c1.patch(f"/api/admin/users/{adm1.id}/", {"role": UserRole.FACULTY}, format="json").status_code == 400
    assert c1.patch(f"/api/admin/users/{adm1.id}/", {"is_active": False}, format="json").status_code == 400
    assert c1.patch(f"/api/admin/users/{adm1.id}/", {"is_suspended": True}, format="json").status_code == 400
    assert c1.delete(f"/api/admin/users/{adm1.id}/").status_code == 400

    c2 = _client_with_reauth(adm2)

    # Concurrent cross-demotion: adm1 tries to demote adm2 while adm2 simultaneously tries to demote adm1
    def _demote(idx: int) -> int:
        try:
            cl, target = (c1, adm2) if idx == 0 else (c2, adm1)
            res = cl.patch(f"/api/admin/users/{target.id}/", {"role": UserRole.FACULTY}, format="json")
            return res.status_code
        finally:
            close_old_connections()

    with ThreadPoolExecutor(max_workers=2) as pool:
        codes = list(pool.map(_demote, [0, 1]))

    active_admins = User.objects.filter(
        role=UserRole.ADMIN, is_active=True, is_suspended=False, is_deleted=False
    ).count()
    assert active_admins >= 1
    assert codes.count(200) <= 1
    assert 400 in codes or active_admins == 2


@pytest.mark.django_db
def test_verification_engine_enforces_faculty_field_perms_connector_and_workbook() -> None:
    admin, _ = create_mfa_admin("adm_ver", "StrongAdm!2026")
    fac = User.objects.create_user(
        username="fac_ver_perm", password="FacPassword!2026", role=UserRole.FACULTY, is_active=True, department="CSE"
    )
    FacultyPermission.objects.create(
        faculty=fac,
        can_view_requests=True,
        allowed_departments=["CSE"],
        allowed_view_field_keys=["REGISTER_NUMBER", "STUDENT_NAME", "FEES_PAID"],
    )
    stu = User.objects.create_user(
        username="STU8801",
        registration_number="STU8801",
        password="StuPassword!2026",
        role=UserRole.STUDENT,
        full_name="Aarav Nair",
        department="CSE",
        is_active=True,
    )
    cat, _ = FieldCategory.objects.get_or_create(slug="ver-perm", defaults={"name": "Verification", "display_order": 1})
    CertificateField.objects.get_or_create(key="FEES_PAID", defaults={"label": "Fees Paid", "category": cat, "source_column": "Fees Paid"})
    CertificateField.objects.get_or_create(key="ATTENDANCE", defaults={"label": "Attendance", "category": cat, "source_column": "Attendance"})

    wb_a = MasterWorkbook.objects.create(
        original_filename="cse_2026.xlsx",
        encrypted_storage_name="cse_2026.bin",
        sha256_plaintext="b" * 64,
        uploaded_by=admin,
    )
    wb_b = MasterWorkbook.objects.create(
        original_filename="ece_2026.xlsx",
        encrypted_storage_name="ece_2026.bin",
        sha256_plaintext="c" * 64,
        uploaded_by=admin,
    )
    StudentMasterRecord.objects.create(
        workbook=wb_a,
        registration_number="STU8801",
        full_name="Aarav Nair",
        department="CSE",
        email="aarav@example.edu",
        values_by_field_id={"FEES_PAID": "Paid", "ATTENDANCE": "94%"},
        raw_columns={
            "Fees Paid": "Paid",
            "Attendance": "94%",
            "Secret Remark": "DO NOT LEAK",
        },
    )

    ct = CertificateType.objects.create(name="Field Perm Cert", category="Academic")
    q_fees = QuestionDefinition.objects.create(
        certificate_type=ct, version=1, order=1, question_text="Fees Status",
        mapped_field_key="FEES_PAID", mapped_workbook=wb_a, mapped_column_name="Fees Paid",
    )
    q_att = QuestionDefinition.objects.create(
        certificate_type=ct, version=1, order=2, question_text="Attendance Pct",
        mapped_field_key="ATTENDANCE", mapped_workbook=wb_a, mapped_column_name="Attendance",
    )
    q_raw = QuestionDefinition.objects.create(
        certificate_type=ct, version=1, order=3, question_text="Internal Remark",
        mapped_field_key="", mapped_workbook=wb_a, mapped_column_name="Secret Remark",
    )
    q_other_wb = QuestionDefinition.objects.create(
        certificate_type=ct, version=1, order=4, question_text="Other Dataset Fees",
        mapped_field_key="FEES_PAID", mapped_workbook=wb_b, mapped_column_name="Fees Paid",
    )

    req_obj = CertificateRequest.objects.create(
        reference_number="REQ-PERM-1",
        student=stu,
        certificate_type=ct,
        question_version=1,
        answers_json=[
            {"question_id": str(q_fees.id), "order": 1, "answer": "Paid"},
            {"question_id": str(q_att.id), "order": 2, "answer": "94%"},
            {"question_id": str(q_raw.id), "order": 3, "answer": "None"},
            {"question_id": str(q_other_wb.id), "order": 4, "answer": "Paid"},
        ],
    )

    c_fac = APIClient()
    c_fac.force_authenticate(user=fac)

    # Mode 1: Local Connector disabled (database fallback)
    resp_db = c_fac.get(f"/api/faculty/requests/{req_obj.id}/")
    assert resp_db.status_code == 200
    report_db = resp_db.json()["request"]["verification_report"]
    rows_db = {r["question"]: r for r in report_db["sections"]["side_by_side_verification"]}

    assert rows_db["Fees Status"]["status"] == "MATCH"
    assert rows_db["Fees Status"]["official_value"] == "Paid"

    # Restricted fields (DEPARTMENT, ATTENDANCE, and unkeyed Secret Remark raw_columns) MUST NOT leak!
    assert rows_db["Department"]["status"] == "RESTRICTED"
    assert rows_db["Department"]["official_value"] is None
    assert rows_db["Attendance Pct"]["status"] == "RESTRICTED"
    assert rows_db["Attendance Pct"]["official_value"] is None
    assert rows_db["Internal Remark"]["status"] == "RESTRICTED"
    assert rows_db["Internal Remark"]["official_value"] is None
    assert "94%" not in str(report_db["sections"]["official_database_information"])
    assert "DO NOT LEAK" not in str(report_db)

    # Question mapped to wb_b MUST NOT silently read wb_a's row for STU8801
    assert rows_db["Other Dataset Fees"]["official_value"] is None
    assert rows_db["Other Dataset Fees"]["status"] == "NOT_IN_DATABASE"

    # Mode 2: Local Connector enabled -> NEVER query local StudentMasterRecord.raw_columns
    cfg = LocalConnectorConfig.objects.first() or LocalConnectorConfig()
    cfg.is_enabled = True
    cfg.connector_url = "http://127.0.0.1:59999"
    cfg.save()
    with patch(
        "apps.masterdata.connector_service.call_local_connector",
        return_value={
            "available": True,
            "data": {
                "records": {
                    "STU8801": {
                        "status": "FOUND",
                        "fields": {
                            "REGISTER_NUMBER": "STU8801",
                            "STUDENT_NAME": "Aarav Nair",
                            "FEES_PAID": "Paid",
                            "ATTENDANCE": "CONNECTOR_RESTRICTED_LEAK",
                        },
                    }
                },
                "missing": [],
                "duplicates": [],
            },
        },
    ):
        resp_conn = c_fac.get(f"/api/faculty/requests/{req_obj.id}/")
        assert resp_conn.status_code == 200
        report_conn = resp_conn.json()["request"]["verification_report"]
        assert report_conn["official_source"] == "local_connector"
        assert "CONNECTOR_RESTRICTED_LEAK" not in str(report_conn)
        rows_conn = {r["question"]: r for r in report_conn["sections"]["side_by_side_verification"]}
        assert rows_conn["Attendance Pct"]["status"] == "RESTRICTED"
        assert rows_conn["Internal Remark"]["status"] == "RESTRICTED"


@pytest.mark.django_db(transaction=True)
def test_masterdata_0004_backfill_migration_and_reversibility() -> None:
    executor = MigrationExecutor(connection)
    orig_targets = executor.loader.graph.leaf_nodes()

    executor.migrate([("masterdata", "0003_masterdataretentionpolicy_portalconfiguration_and_more")])
    old_apps = executor.loader.project_state(
        [("masterdata", "0003_masterdataretentionpolicy_portalconfiguration_and_more")]
    ).apps
    OldWorkbook = old_apps.get_model("masterdata", "MasterWorkbook")
    w_clean = OldWorkbook.objects.create(
        original_filename="clean.xlsx",
        encrypted_storage_name="clean.bin",
        sha256_plaintext="1" * 64,
        total_rows=10,
        valid_rows=10,
        duplicate_rows=0,
        missing_field_rows=0,
    )
    w_partial = OldWorkbook.objects.create(
        original_filename="partial.xlsx",
        encrypted_storage_name="partial.bin",
        sha256_plaintext="2" * 64,
        total_rows=10,
        valid_rows=8,
        duplicate_rows=2,
        missing_field_rows=0,
    )
    w_empty = OldWorkbook.objects.create(
        original_filename="empty.xlsx",
        encrypted_storage_name="empty.bin",
        sha256_plaintext="3" * 64,
        total_rows=0,
        valid_rows=0,
    )

    try:
        # Apply 0004 forward -> RunPython should backfill IMPORTED, PARTIAL, UPLOADED
        executor.loader.build_graph()
        executor.migrate([("masterdata", "0004_masterworkbook_delete_reason_and_more")])
        new_apps = executor.loader.project_state(
            [("masterdata", "0004_masterworkbook_delete_reason_and_more")]
        ).apps
        NewWorkbook = new_apps.get_model("masterdata", "MasterWorkbook")
        assert NewWorkbook.objects.get(id=w_clean.id).import_status == "IMPORTED"
        assert NewWorkbook.objects.get(id=w_partial.id).import_status == "PARTIAL"
        assert NewWorkbook.objects.get(id=w_empty.id).import_status == "UPLOADED"

        # Reverse cleanly back to 0003 without IrreversibleError
        executor.loader.build_graph()
        executor.migrate([("masterdata", "0003_masterdataretentionpolicy_portalconfiguration_and_more")])
    finally:
        # Restore full schema state so subsequent tests have all tables intact
        MigrationExecutor(connection).migrate(orig_targets)
        MasterWorkbook.objects.filter(id__in=[w_clean.id, w_partial.id, w_empty.id]).delete()


@pytest.mark.django_db
@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend", EMAIL_HOST="smtp.example.edu", EXPOSE_DEV_OTP=False)
def test_student_passcode_recovery_revokes_older_active_sessions() -> None:
    StudentMasterRecord.objects.create(
        registration_number="STUREV01",
        full_name="Priya Menon",
        department="ECE",
        email="priya@example.edu",
    )

    # First login establishes old session A
    c_old = APIClient()
    r1 = c_old.post(
        "/api/auth/student/initiate/",
        {
            "register_number": "STUREV01",
            "full_name": "Priya Menon",
            "verification_email": "priya@example.edu",
        },
        format="json",
    )
    assert r1.status_code == 200 and r1.json()["otp_required"] is True
    otp1 = re.search(r"(\d{6})", mail.outbox[-1].body).group(1)
    v1 = c_old.post(
        "/api/auth/student/verify/",
        {"challenge_id": r1.json()["challenge_id"], "code": otp1, "passcode": "OldPasscode!1"},
        format="json",
    )
    assert v1.status_code == 200
    assert c_old.get("/api/student/profile/").status_code == 200

    # Student initiates OTP recovery & sets a new passcode on Browser B -> Browser A session revoked!
    c_new = APIClient()
    r2 = c_new.post(
        "/api/auth/student/initiate/",
        {
            "register_number": "STUREV01",
            "full_name": "Priya Menon",
            "verification_email": "priya@example.edu",
            "send_otp": True,
        },
        format="json",
    )
    assert r2.status_code == 200 and r2.json()["otp_required"] is True
    otp2 = re.search(r"(\d{6})", mail.outbox[-1].body).group(1)
    v2 = c_new.post(
        "/api/auth/student/verify/",
        {"challenge_id": r2.json()["challenge_id"], "code": otp2, "passcode": "NewRecovered!9"},
        format="json",
    )
    assert v2.status_code == 200

    stu = User.objects.get(registration_number="STUREV01")
    active_sessions = UserSession.objects.filter(user=stu, is_revoked=False).count()
    assert active_sessions == 1
    assert c_old.get("/api/student/profile/").status_code == 403
    assert c_new.get("/api/student/profile/").status_code == 200


@pytest.mark.django_db
def test_question_metadata_redacted_for_students_and_redos_rejected() -> None:
    admin, _ = create_mfa_admin("adm_qsec", "StrongAdm!2026")
    stu = User.objects.create_user(
        username="STUQ01", registration_number="STUQ01", password="StuPassword!2026", role=UserRole.STUDENT, is_active=True
    )
    wb = MasterWorkbook.objects.create(
        original_filename="secret_master_schema.xlsx",
        encrypted_storage_name="secret_schema.bin",
        sha256_plaintext="d" * 64,
        detected_headers=["Register Number", "Confidential Disciplinary Status"],
        uploaded_by=admin,
    )
    ct = CertificateType.objects.create(name="Conduct Cert Sec", category="Discipline")

    c_adm = APIClient()
    c_adm.force_authenticate(user=admin)
    sess = c_adm.session
    sess["mfa_verified"] = True
    sess.save()

    # Reject dangerous ReDoS / lookaround / overlong regex patterns cleanly
    for bad_pat in ("(a+)+$", "(a|aa)*$", "(.*foo){4}", "(?=admin)[a-z]+", r"(\w)\1", "a" * 130):
        bad_res = c_adm.post(
            f"/api/admin/certificate-types/{ct.id}/questions/",
            {
                "questions": [
                    {
                        "order": 1,
                        "question_text": "Code",
                        "answer_type": "text",
                        "validation_rules_json": {"pattern": bad_pat},
                    }
                ]
            },
            format="json",
        )
        assert bad_res.status_code == 400, f"Pattern should be rejected: {bad_pat}"

    # Valid safe regex pattern succeeds along with workbook column mapping & eligibility rule
    ok_res = c_adm.post(
        f"/api/admin/certificate-types/{ct.id}/questions/",
        {
            "questions": [
                {
                    "order": 1,
                    "question_text": "Course Code",
                    "answer_type": "text",
                    "validation_rules_json": {"pattern": r"^[A-Z]{2,4}-\d{3}$"},
                    "eligibility_rule_json": {"expected_answer": "CS-101", "on_fail": "warn"},
                    "mapped_workbook_id": str(wb.id),
                    "mapped_column_name": "Confidential Disciplinary Status",
                    "mapped_field_key": "DISCIPLINARY_STATUS",
                    "verification_mode": "auto_compare",
                }
            ]
        },
        format="json",
    )
    assert ok_res.status_code == 200
    assert ok_res.json()["questions"][0]["mapped_column_name"] == "Confidential Disciplinary Status"

    # Admin sees full internal mapping metadata
    adm_get = c_adm.get(f"/api/student/certificate-types/{ct.id}/questions/")
    assert adm_get.status_code == 200
    assert adm_get.json()["questions"][0]["mapped_workbook_name"] == "secret_master_schema.xlsx"

    # Student MUST NOT see workbook/column mapping, eligibility rule, or internal flags!
    c_stu = APIClient()
    c_stu.force_authenticate(user=stu)
    stu_get = c_stu.get(f"/api/student/certificate-types/{ct.id}/questions/")
    assert stu_get.status_code == 200
    q_stu = stu_get.json()["questions"][0]
    assert q_stu["question_text"] == "Course Code"
    assert q_stu["validation_rules_json"]["pattern"] == r"^[A-Z]{2,4}-\d{3}$"
    for forbidden_key in (
        "mapped_workbook_id",
        "mapped_workbook_name",
        "mapped_sheet",
        "mapped_column_name",
        "mapped_field_key",
        "eligibility_rule_json",
        "verification_mode",
        "requires_human_judgment",
        "is_additional_info",
    ):
        assert forbidden_key not in q_stu

    # Overlong answer (>500 chars) submitted to regex question is rejected cleanly before regex execution
    StudentMasterRecord.objects.create(registration_number="STUQ01", full_name="Student Q", department="CSE", workbook=wb)
    stu.department = "CSE"
    stu.save(update_fields=["department"])
    long_sub = c_stu.post(
        "/api/student/requests/",
        {
            "certificate_type_id": str(ct.id),
            "answers": [{"question_id": q_stu["id"], "order": 1, "answer": "A" * 600}],
        },
        format="json",
    )
    assert long_sub.status_code == 400


@pytest.mark.django_db
def test_permanent_purge_storage_failure_queues_retryable_cleanup_and_recovers() -> None:
    admin, secret = create_mfa_admin("adm_purge_retry", "StrongAdm!2026")
    rel_key = "workbooks/retry_test_wb.bin"
    private_storage.put_bytes(rel_key, b"encrypted-workbook-payload")
    assert private_storage.exists(rel_key)

    wb = MasterWorkbook.objects.create(
        original_filename="retry_purge.xlsx",
        encrypted_storage_name="retry_test_wb.bin",
        sha256_plaintext="e" * 64,
        uploaded_by=admin,
        is_deleted=True,
    )

    c_adm = APIClient()
    c_adm.force_authenticate(user=admin)
    sess = c_adm.session
    sess["mfa_verified"] = True
    sess["explicit_reauth_at"] = timezone.now().timestamp()
    sess.save()

    # Transient storage failure during permanent purge must NOT fail DB deletion or abandon the file!
    with patch.object(private_storage, "delete_bytes", side_effect=OSError("Transient storage I/O failure")):
        res = c_adm.delete(
            f"/api/admin/workbooks/{wb.id}/?permanent=true",
            {"confirm_phrase": "PERMANENTLY DELETE", "reason": "Cleanup test"},
            format="json",
        )
    assert res.status_code == 200
    body = res.json()
    assert body["storage_cleanup_status"] == JobStatus.RETRYING
    assert not MasterWorkbook.objects.filter(id=wb.id).exists()
    assert private_storage.exists(rel_key)  # Still present until retry succeeds

    job = BackgroundJob.objects.get(id=body["storage_cleanup_job_id"])
    assert job.job_type == "STORAGE_DELETE"
    assert job.status == JobStatus.RETRYING
    assert "Transient storage I/O failure" in job.error

    # Advance next_retry_at and run background worker claim + execute once storage recovers
    job.next_retry_at = timezone.now() - timedelta(seconds=1)
    job.save(update_fields=["next_retry_at"])

    claimed = claim_next_job("test-worker-1")
    assert claimed is not None and claimed.id == job.id
    execute_job(str(claimed.id), worker_id="test-worker-1")

    job.refresh_from_db()
    assert job.status == JobStatus.COMPLETED
    assert not private_storage.exists(rel_key)


@pytest.mark.django_db
@override_settings(ENVIRONMENT_LABEL="STAGING / TESTING")
def test_portal_context_exposes_environment_label_without_hardcoding() -> None:
    anon = APIClient()
    res = anon.get("/api/portal/context/")
    assert res.status_code == 200
    body = res.json()
    assert body["environment_label"] == "STAGING / TESTING"
    assert body["is_staging"] is True

    with override_settings(ENVIRONMENT_LABEL="PRODUCTION"):
        res_prod = anon.get("/api/portal/context/")
        assert res_prod.status_code == 200
        assert res_prod.json()["environment_label"] == "PRODUCTION"
        assert res_prod.json()["is_staging"] is False


@pytest.mark.django_db
def test_deleted_user_identifier_reuse_and_students_excluded_from_users() -> None:
    admin, _ = create_mfa_admin(username="reuse_adm", password="StrongAdm!2026")
    # Create a Student account and a soft-deleted legacy Faculty account holding the raw username
    StudentMasterRecord.objects.create(registration_number="STU7001", full_name="Master Only Student", department="CSE")
    User.objects.create_user(username="STU7001", registration_number="STU7001", role=UserRole.STUDENT, full_name="Master Only Student")
    User.objects.create_user(username="legacy_deleted_fac", role=UserRole.FACULTY, full_name="Legacy Deleted", is_active=False, is_deleted=True)

    c_adm = APIClient()
    c_adm.force_authenticate(user=admin)

    # 1. Default /api/admin/users/ listing must exclude STUDENT accounts
    users_res = c_adm.get("/api/admin/users/")
    assert users_res.status_code == 200
    roles = {u["role"] for u in users_res.json()["results"]}
    assert UserRole.STUDENT not in roles
    assert "STU7001" not in [u["username"] for u in users_res.json()["results"]]

    # 2. Re-creating an identifier previously soft-deleted as a legacy account must succeed cleanly
    recreate_legacy = c_adm.post(
        "/api/admin/users/",
        {"username": "legacy_deleted_fac", "registration_number": "legacy_deleted_fac", "role": "FACULTY", "full_name": "Fresh Staff"},
        format="json",
    )
    assert recreate_legacy.status_code == 201
    assert recreate_legacy.json()["user"]["username"] == "legacy_deleted_fac"

    # 3. Soft-deleting an account immediately releases its username for new creation and blocks conflicting restore
    created = c_adm.post(
        "/api/admin/users/",
        {"username": "fac_reusable", "registration_number": "fac_reusable", "role": "FACULTY", "full_name": "First Holder"},
        format="json",
    )
    assert created.status_code == 201
    first_id = created.json()["user"]["id"]

    soft_del = c_adm.delete(f"/api/admin/users/{first_id}/")
    assert soft_del.status_code == 200
    assert soft_del.json()["deletion_type"] == "soft"

    recreated = c_adm.post(
        "/api/admin/users/",
        {"username": "fac_reusable", "registration_number": "fac_reusable", "role": "FACULTY", "full_name": "Second Holder"},
        format="json",
    )
    assert recreated.status_code == 201
    assert recreated.json()["user"]["username"] == "fac_reusable"

    # Attempting to restore the superseded deleted row while 'fac_reusable' is active returns 409 safely
    restore_conflict = c_adm.post(f"/api/admin/users/{first_id}/restore/")
    assert restore_conflict.status_code == 409


@pytest.mark.django_db
def test_wipe_all_operational_data_preserves_staff_users() -> None:
    admin, adm_secret = create_mfa_admin(username="wipe_adm", password="StrongAdm!2026")
    fac = User.objects.create_user(username="wipe_fac", password="StrongFac!2026", role=UserRole.FACULTY, full_name="Keep Faculty", is_active=True)
    FacultyPermission.objects.create(faculty=fac, can_view_requests=True, can_approve=True)
    stu = User.objects.create_user(username="WIPE_STU_1", registration_number="WIPE_STU_1", role=UserRole.STUDENT, full_name="Temp Student")

    wb = MasterWorkbook.objects.create(
        original_filename="wipe_test.xlsx",
        encrypted_storage_name="wipe_wb.enc",
        sha256_plaintext="a" * 64,
        uploaded_by=admin,
        total_rows=1,
        valid_rows=1,
    )
    private_storage.put_bytes("workbooks/wipe_wb.enc", b"enc-wb")
    StudentMasterRecord.objects.create(workbook=wb, registration_number="WIPE_STU_1", full_name="Temp Student", department="CSE")

    tpl = CertificateTemplate.objects.create(name="Temp Tpl", original_filename="t.pdf", storage_name="wipe_tpl.pdf", uploaded_by=admin)
    private_storage.put_bytes("templates/wipe_tpl.pdf", b"%PDF-1.4")
    evt = Event.objects.create(name="Temp Event")
    ctype = CertificateType.objects.create(name="Temp Cert", event=evt, template=tpl)
    QuestionDefinition.objects.create(certificate_type=ctype, question_text="Team Name", order=1)
    req = CertificateRequest.objects.create(reference_number="REQ-WIPE-001", student=stu, certificate_type=ctype)
    IssuedCertificate.objects.create(
        request=req,
        student=stu,
        certificate_type=ctype,
        certificate_number="CERT-WIPE-001",
        serial_number=1,
        storage_name="wipe_cert.pdf.enc",
        issued_by=admin,
    )
    private_storage.put_bytes("issued/wipe_cert.pdf.enc", b"enc-pdf")
    Notification.objects.create(recipient=stu, title="Notice", message="Test")

    # Non-admin blocked
    c_fac = APIClient()
    c_fac.force_authenticate(user=fac)
    assert c_fac.post("/api/admin/master-records/wipe-all/", {"dry_run": True}, format="json").status_code == 403

    c_adm = APIClient()
    c_adm.force_authenticate(user=admin)

    # Dry run does not mutate anything
    dry = c_adm.post("/api/admin/master-records/wipe-all/", {"dry_run": True, "wipe_student_accounts": True}, format="json")
    assert dry.status_code == 200
    assert dry.json()["impact"]["issued_certificates"] == 1
    assert dry.json()["impact"]["master_workbooks"] == 1
    assert dry.json()["preserved"]["admin_users"] == 1
    assert dry.json()["preserved"]["faculty_users"] == 1
    assert IssuedCertificate.objects.count() == 1

    # Reauth required for actual wipe
    no_reauth = c_adm.post(
        "/api/admin/master-records/wipe-all/",
        {"dry_run": False, "confirm_phrase": "WIPE ALL DATA", "reason": "Clean reset"},
        format="json",
    )
    assert no_reauth.status_code == 403
    assert no_reauth.json()["reauth_required"] is True

    reauth_with_totp(c_adm, "StrongAdm!2026", adm_secret)

    # Wrong phrase blocked
    bad_phrase = c_adm.post(
        "/api/admin/master-records/wipe-all/",
        {"dry_run": False, "confirm_phrase": "delete", "reason": "Clean reset"},
        format="json",
    )
    assert bad_phrase.status_code == 400

    res = c_adm.post(
        "/api/admin/master-records/wipe-all/",
        {"dry_run": False, "wipe_student_accounts": True, "confirm_phrase": "WIPE ALL DATA", "reason": "Stage reset"},
        format="json",
    )
    assert res.status_code == 200
    assert MasterWorkbook.objects.count() == 0
    assert StudentMasterRecord.objects.count() == 0
    assert Event.objects.count() == 0
    assert CertificateType.objects.count() == 0
    assert QuestionDefinition.objects.count() == 0
    assert CertificateTemplate.objects.count() == 0
    assert CertificateRequest.objects.count() == 0
    assert IssuedCertificate.objects.count() == 0
    assert Notification.objects.count() == 0
    assert not private_storage.exists("workbooks/wipe_wb.enc")
    assert not private_storage.exists("templates/wipe_tpl.pdf")
    assert not private_storage.exists("issued/wipe_cert.pdf.enc")

    # Staff Users & Audit Chain remain completely preserved
    assert User.objects.filter(username="wipe_adm", role=UserRole.ADMIN, is_active=True).exists()
    assert User.objects.filter(username="wipe_fac", role=UserRole.FACULTY, is_active=True).exists()
    assert FacultyPermission.objects.filter(faculty=fac, can_approve=True).exists()
    assert not User.objects.filter(username="WIPE_STU_1").exists()
    assert AuditLog.objects.filter(action="admin_wipe_all_data_except_users").exists()
    chain_ok, _, chain_msg = verify_audit_chain()
    assert chain_ok is True, chain_msg


