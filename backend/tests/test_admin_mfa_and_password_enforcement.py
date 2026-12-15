"""Tests for Mandatory Admin TOTP MFA, Forced Password Change, MFA Rotation/Disable Guards, Recovery Codes, and Session Revocation."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

import pyotp
import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import FacultyPermission, TOTPBackupCode, User, UserRole, UserSession
from apps.audit.models import AuditLog
from apps.masterdata.models import StudentMasterRecord
from tests.helpers import create_mfa_admin


@pytest.mark.django_db
def test_mandatory_admin_mfa_onboarding_enforcement_and_no_bypass() -> None:
    # 1. Bootstrap/new Admin starts with must_change_password=True and mfa_enabled=False
    admin = User.objects.create_user(
        username="adm_onboard",
        password="InitialTemp!2026",
        role=UserRole.ADMIN,
        full_name="Onboard Admin",
        is_active=True,
        mfa_enabled=False,
        must_change_password=True,
    )

    # Admin cannot bypass MFA via student login route even if matching master record exists
    StudentMasterRecord.objects.create(
        registration_number="adm_onboard",
        full_name="Onboard Admin",
        department="IT",
        email="adm@example.edu",
    )
    stu_bypass = APIClient()
    assert (
        stu_bypass.post(
            "/api/auth/student/initiate/",
            {
                "register_number": "adm_onboard",
                "full_name": "Onboard Admin",
                "verification_email": "adm@example.edu",
                "passcode": "AttemptBypass99",
            },
            format="json",
        ).status_code
        == 403
    )

    # Even with force_authenticate, non-MFA / pending-password Admin is blocked from Admin APIs
    c_force = APIClient()
    c_force.force_authenticate(user=admin)
    r_pw_gate = c_force.get("/api/admin/users/")
    assert r_pw_gate.status_code == 403
    assert r_pw_gate.json()["password_change_required"] is True

    # 2. HTTP session login succeeds into restricted onboarding session
    c_adm = APIClient()
    login_res = c_adm.post(
        "/api/auth/login/",
        {"identifier": "adm_onboard", "password": "InitialTemp!2026", "portal": "ADMIN"},
        format="json",
    )
    assert login_res.status_code == 200
    assert login_res.json()["mfa_enrollment_required"] is True
    assert login_res.json()["user"]["must_change_password"] is True
    assert login_res.json()["user"]["mfa_enabled"] is False

    # Another browser holding an older session for adm_onboard
    other_session_client = APIClient()
    assert (
        other_session_client.post(
            "/api/auth/login/",
            {"identifier": "adm_onboard", "password": "InitialTemp!2026", "portal": "ADMIN"},
            format="json",
        ).status_code
        == 200
    )

    # Protected endpoints remain blocked during password_change_required
    assert c_adm.get("/api/admin/users/").status_code == 403
    assert c_adm.get("/api/notifications/").status_code == 403
    assert c_adm.get("/api/events/pulse/").status_code == 403

    # /api/auth/me/ stays accessible
    me1 = c_adm.get("/api/auth/me/")
    assert me1.status_code == 200
    assert me1.json()["user"]["must_change_password"] is True
    assert me1.json()["mfa_session_verified"] is False

    # Same password rejected on Change Password
    same_pw = c_adm.post(
        "/api/auth/change-password/",
        {"current_password": "InitialTemp!2026", "new_password": "InitialTemp!2026"},
        format="json",
    )
    assert same_pw.status_code == 400

    # Valid Change Password clears must_change_password, revokes other session, keeps Admin on MFA gate
    chg_ok = c_adm.post(
        "/api/auth/change-password/",
        {"current_password": "InitialTemp!2026", "new_password": "RotatedStrong!2026"},
        format="json",
    )
    assert chg_ok.status_code == 200
    assert chg_ok.json()["user"]["must_change_password"] is False
    assert chg_ok.json()["revoked_other_sessions"] >= 1

    # Other browser's session was revoked cleanly!
    assert other_session_client.get("/api/auth/me/").status_code == 403

    # Admin APIs are STILL blocked with mfa_setup_required=True until TOTP MFA is enabled!
    blocked_mfa = c_adm.get("/api/admin/users/")
    assert blocked_mfa.status_code == 403
    assert blocked_mfa.json()["mfa_setup_required"] is True

    # 3. Complete mandatory TOTP MFA enrollment
    setup_res = c_adm.post("/api/auth/mfa/setup/", {}, format="json")
    assert setup_res.status_code == 200
    secret = setup_res.json()["secret"]
    assert "otpauth://" in setup_res.json()["provisioning_uri"]

    # Wrong code rejected & MFA stays disabled
    bad_en = c_adm.post("/api/auth/mfa/enable/", {"code": "000000"}, format="json")
    assert bad_en.status_code == 400
    admin.refresh_from_db()
    assert admin.mfa_enabled is False

    # Valid code enables MFA, verifies session, returns 8 single-use recovery codes once, unlocks Admin APIs!
    good_en = c_adm.post("/api/auth/mfa/enable/", {"code": pyotp.TOTP(secret).now()}, format="json")
    assert good_en.status_code == 200
    assert good_en.json()["user"]["mfa_enabled"] is True
    backup_codes = good_en.json()["backup_codes"]
    assert len(backup_codes) == 8

    # Now protected Admin endpoints succeed!
    assert c_adm.get("/api/admin/users/").status_code == 200
    assert c_adm.get("/api/auth/me/").json()["mfa_session_verified"] is True

    # 4. Admins CANNOT disable mandatory MFA via backend endpoint
    dis_res = c_adm.post(
        "/api/auth/mfa/disable/",
        {"password": "RotatedStrong!2026", "totp_code": pyotp.TOTP(secret).now()},
        format="json",
    )
    assert dis_res.status_code == 403
    assert dis_res.json()["code"] == "mfa_mandatory"
    assert AuditLog.objects.filter(action="admin_mfa_disable_blocked", actor_id=str(admin.id)).exists()


@pytest.mark.django_db
def test_admin_mfa_rotation_protection_recovery_codes_and_session_revocation() -> None:
    admin, old_secret = create_mfa_admin("adm_rot", "StrongAdm!2026")
    t0 = timezone.now()

    # Log in two separate browser clients across distinct valid TOTP steps (S-1 and S)
    c_main = APIClient()
    c_other = APIClient()
    with patch("django.utils.timezone.now", return_value=t0):
        res1 = c_main.post(
            "/api/auth/login/",
            {
                "identifier": "adm_rot",
                "password": "StrongAdm!2026",
                "totp_code": pyotp.TOTP(old_secret).at(t0 - timedelta(seconds=30)),
                "portal": "ADMIN",
            },
            format="json",
        )
        assert res1.status_code == 200
        res2 = c_other.post(
            "/api/auth/login/",
            {
                "identifier": "adm_rot",
                "password": "StrongAdm!2026",
                "totp_code": pyotp.TOTP(old_secret).at(t0),
                "portal": "ADMIN",
            },
            format="json",
        )
        assert res2.status_code == 200

    # Active sessions list does not expose raw session keys
    sess_list = c_main.get("/api/auth/sessions/")
    assert sess_list.status_code == 200
    assert len(sess_list.json()["results"]) == 2
    assert "session_key" not in sess_list.json()["results"][0]

    # Starting MFA rotation WITHOUT explicit password + current TOTP re-auth fails (403)
    assert c_main.post("/api/auth/mfa/setup/", {}, format="json").status_code == 403

    # Starting rotation WITH password + current TOTP (S+1) returns pending secret WITHOUT breaking existing secret
    with patch("django.utils.timezone.now", return_value=t0):
        rot_init = c_main.post(
            "/api/auth/mfa/setup/",
            {"password": "StrongAdm!2026", "totp_code": pyotp.TOTP(old_secret).at(t0 + timedelta(seconds=30))},
            format="json",
        )
    assert rot_init.status_code == 200
    assert rot_init.json()["rotating"] is True
    new_secret = rot_init.json()["secret"]
    assert new_secret != old_secret

    # Before confirming new secret, OLD authenticator code (on next TOTP window) STILL logs in cleanly!
    t_next = t0 + timedelta(seconds=60)
    c_probe = APIClient()
    with patch("django.utils.timezone.now", return_value=t_next):
        assert (
            c_probe.post(
                "/api/auth/login/",
                {
                    "identifier": "adm_rot",
                    "password": "StrongAdm!2026",
                    "totp_code": pyotp.TOTP(old_secret).at(t_next),
                    "portal": "ADMIN",
                },
                format="json",
            ).status_code
            == 200
        )

    # Confirm rotation with new 6-digit code -> commits new secret and revokes other sessions!
    with patch("django.utils.timezone.now", return_value=t_next):
        rot_fin = c_main.post(
            "/api/auth/mfa/enable/",
            {"code": pyotp.TOTP(new_secret).at(t_next)},
            format="json",
        )
    assert rot_fin.status_code == 200
    assert rot_fin.json()["revoked_other_sessions"] >= 1
    assert c_other.get("/api/admin/users/").status_code == 403
    assert c_probe.get("/api/admin/users/").status_code == 403
    assert c_main.get("/api/admin/users/").status_code == 200

    # Backup recovery codes: GET never reveals plaintext codes; POST requires explicit reauth and revokes others
    bc_meta = c_main.get("/api/auth/mfa/backup-codes/")
    assert bc_meta.status_code == 200
    assert bc_meta.json()["codes_retrievable"] is False
    assert "backup_codes" not in bc_meta.json()

    assert c_main.post("/api/auth/mfa/backup-codes/", {}, format="json").status_code == 403
    t_bc = t0 + timedelta(seconds=90)
    with patch("django.utils.timezone.now", return_value=t_bc):
        gen_bc = c_main.post(
            "/api/auth/mfa/backup-codes/",
            {"password": "StrongAdm!2026", "totp_code": pyotp.TOTP(new_secret).at(t_bc)},
            format="json",
        )
    assert gen_bc.status_code == 200
    codes = gen_bc.json()["backup_codes"]
    assert len(codes) == 8
    # Stored hashed, not plaintext
    assert not TOTPBackupCode.objects.filter(user=admin, code_hash=codes[0]).exists()

    # Single-use backup recovery code login works once then fails
    c_rec = APIClient()
    ok_bc = c_rec.post(
        "/api/auth/login/",
        {"identifier": "adm_rot", "password": "StrongAdm!2026", "backup_code": codes[0], "portal": "ADMIN"},
        format="json",
    )
    assert ok_bc.status_code == 200
    assert c_rec.get("/api/admin/users/").status_code == 200
    assert (
        APIClient()
        .post(
            "/api/auth/login/",
            {"identifier": "adm_rot", "password": "StrongAdm!2026", "backup_code": codes[0], "portal": "ADMIN"},
            format="json",
        )
        .status_code
        == 401
    )

    # Forced Django session without mfa_verified=True cannot access Admin APIs
    unverified_client = APIClient()
    unverified_client.force_login(admin)  # Django session without mfa_verified flag
    r_unver = unverified_client.get("/api/admin/users/")
    assert r_unver.status_code == 403
    assert r_unver.json()["mfa_verification_required"] is True


@pytest.mark.django_db
def test_faculty_account_mfa_workflow_intact_and_role_promotion_revokes_session() -> None:
    admin, adm_secret = create_mfa_admin("adm_fac_test", "StrongAdm!2026")
    fac = User.objects.create_user(
        username="fac_sec",
        password="OldFacPassword!2026",
        role=UserRole.FACULTY,
        full_name="Faculty Member",
        is_active=True,
        must_change_password=True,
    )
    FacultyPermission.objects.create(faculty=fac, can_view_requests=True, can_approve=True)

    # Faculty with must_change_password=True is blocked from Faculty APIs until password changed
    c_fac = APIClient()
    l1 = c_fac.post("/api/auth/login/", {"identifier": "fac_sec", "password": "OldFacPassword!2026", "portal": "FACULTY"}, format="json")
    assert l1.status_code == 200
    assert l1.json()["user"]["must_change_password"] is True
    assert c_fac.get("/api/faculty/requests/").status_code == 403

    # Change password unlocks Faculty Portal cleanly (without mandatory MFA block)
    chg = c_fac.post(
        "/api/auth/change-password/",
        {"current_password": "OldFacPassword!2026", "new_password": "NewFacPassword!2026"},
        format="json",
    )
    assert chg.status_code == 200
    assert c_fac.get("/api/faculty/requests/").status_code == 200

    # Faculty Account & MFA workflow: setup -> enable (S-1) -> TOTP login (S) -> optional disable (S+1)
    t_fac = timezone.now()
    sec_res = c_fac.post("/api/auth/mfa/setup/", {}, format="json")
    assert sec_res.status_code == 200
    fac_secret = sec_res.json()["secret"]
    with patch("django.utils.timezone.now", return_value=t_fac):
        en_res = c_fac.post(
            "/api/auth/mfa/enable/",
            {"code": pyotp.TOTP(fac_secret).at(t_fac - timedelta(seconds=30))},
            format="json",
        )
        assert en_res.status_code == 200
        assert en_res.json()["user"]["mfa_enabled"] is True
        assert len(en_res.json()["backup_codes"]) == 8

        # Fresh Faculty login enforces TOTP challenge
        c_fac2 = APIClient()
        assert c_fac2.post("/api/auth/login/", {"identifier": "fac_sec", "password": "NewFacPassword!2026", "portal": "FACULTY"}, format="json").json().get("mfa_required") is True
        assert c_fac2.post("/api/auth/login/", {"identifier": "fac_sec", "password": "NewFacPassword!2026", "totp_code": pyotp.TOTP(fac_secret).at(t_fac), "portal": "FACULTY"}, format="json").status_code == 200

        # Faculty disables optional MFA with explicit password + TOTP re-auth -> old c_fac session revoked
        dis_ok = c_fac2.post(
            "/api/auth/mfa/disable/",
            {"password": "NewFacPassword!2026", "totp_code": pyotp.TOTP(fac_secret).at(t_fac + timedelta(seconds=30))},
            format="json",
        )
    assert dis_ok.status_code == 200
    assert dis_ok.json()["user"]["mfa_enabled"] is False
    assert c_fac.get("/api/faculty/requests/").status_code == 403

    # Promoting Faculty to Admin immediately revokes active sessions and mandates MFA on Admin portal!
    c_adm = APIClient()
    c_adm.force_authenticate(user=admin)
    assert c_adm.post("/api/auth/reauthenticate/", {"password": "StrongAdm!2026", "totp_code": pyotp.TOTP(adm_secret).now()}, format="json").status_code == 200
    prom = c_adm.patch(f"/api/admin/users/{fac.id}/", {"role": UserRole.ADMIN}, format="json")
    assert prom.status_code == 200
    assert c_fac2.get("/api/auth/me/").status_code == 403
