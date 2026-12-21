"""Tests for encrypted backup creation, checksum verification, download, restore, separate backup clearing, and clean-environment restoration."""

from __future__ import annotations

from pathlib import Path

import pytest
from rest_framework.test import APIClient

from apps.accounts.models import FacultyPermission, User, UserRole
from apps.accounts.storage_backend import private_storage
from apps.audit.backup_service import create_encrypted_portal_backup, restore_encrypted_portal_backup
from apps.certificates.models import Event
from tests.helpers import create_mfa_admin, reauth_with_totp


@pytest.mark.django_db
def test_encrypted_backup_and_clean_restore(tmp_path: Path) -> None:
    sample_tpl = b"encrypted-template-payload-v1"
    sample_issued = b"encrypted-issued-pdf-payload-v1"
    private_storage.put_bytes("templates/sample_tpl.pdf.enc", sample_tpl)
    private_storage.put_bytes("issued/sample_cert.pdf.enc", sample_issued)

    backup_info = create_encrypted_portal_backup(retain_days=14)
    assert backup_info["valid"] is True
    assert backup_info["file_count"] >= 2

    restore_root = tmp_path / "clean_restore_storage"
    res = restore_encrypted_portal_backup(
        backup_info["path"],
        target_storage_root=restore_root,
        restore_db=False,
    )
    assert res["valid"] is True
    assert res["restored_files"] >= 2
    assert (restore_root / "templates" / "sample_tpl.pdf.enc").read_bytes() == sample_tpl
    assert (restore_root / "issued" / "sample_cert.pdf.enc").read_bytes() == sample_issued


@pytest.mark.django_db
def test_admin_backup_api_download_verify_clear_separate_from_wipe() -> None:
    admin, adm_secret = create_mfa_admin("bak_adm", "StrongAdm!2026")
    fac = User.objects.create_user(username="bak_fac", password="StrongFac!2026", role=UserRole.FACULTY, is_active=True)
    FacultyPermission.objects.create(faculty=fac, can_view_requests=True, can_approve=True, can_generate_certificates=True)
    evt = Event.objects.create(name="Backup Preserved Test Event")
    private_storage.put_bytes("workbooks/bak_wb.enc", b"enc-wb")

    # Non-admin blocked from all backup endpoints
    c_fac = APIClient()
    c_fac.force_authenticate(user=fac)
    assert c_fac.get("/api/admin/backups/").status_code == 403
    assert c_fac.post("/api/admin/backups/clear/", {"clear_all": True, "confirm_phrase": "CLEAR BACKUPS"}, format="json").status_code == 403

    c_adm = APIClient()
    c_adm.force_authenticate(user=admin)
    reauth_with_totp(c_adm, "StrongAdm!2026", adm_secret)

    # Create encrypted backup covering DB + files
    cr = c_adm.post("/api/admin/backups/", {}, format="json")
    assert cr.status_code == 201
    fname = cr.json()["filename"]

    # List & verify integrity
    ls = c_adm.get("/api/admin/backups/")
    assert ls.status_code == 200
    assert any(b["filename"] == fname for b in ls.json()["results"])

    ver = c_adm.post(f"/api/admin/backups/{fname}/verify/", {}, format="json")
    assert ver.status_code == 200 and ver.json()["valid"] is True

    # Download requires path safety + valid file stream
    dl = c_adm.get(f"/api/admin/backups/{fname}/download/")
    assert dl.status_code == 200
    assert len(b"".join(dl.streaming_content)) > 0
    assert c_adm.get("/api/admin/backups/..%2F..%2Fetc%2Fpasswd/download/").status_code == 404

    # Server Wipe preserves Management, Faculty Powers, AND Saved Backups!
    wipe_dry = c_adm.post("/api/admin/master-records/wipe-all/", {"dry_run": True}, format="json")
    assert wipe_dry.status_code == 200
    assert wipe_dry.json()["preserved"]["faculty_permissions"] == 1
    assert wipe_dry.json()["preserved"]["backup_archives"] >= 1

    wipe_exec = c_adm.post(
        "/api/admin/master-records/wipe-all/",
        {"dry_run": False, "confirm_phrase": "WIPE ALL DATA", "reason": "Verify backup survival"},
        format="json",
    )
    assert wipe_exec.status_code == 200
    assert Event.objects.count() == 0
    assert FacultyPermission.objects.filter(faculty=fac, can_approve=True).exists()
    assert c_adm.post(f"/api/admin/backups/{fname}/verify/", {}, format="json").json()["valid"] is True

    # Separate Clear Backups deletes archives cleanly without disturbing live management/events
    Event.objects.create(name="Live Event After Wipe")
    bad_clear = c_adm.post("/api/admin/backups/clear/", {"clear_all": True, "confirm_phrase": "wrong"}, format="json")
    assert bad_clear.status_code == 400
    ok_clear = c_adm.post("/api/admin/backups/clear/", {"clear_all": True, "confirm_phrase": "CLEAR BACKUPS"}, format="json")
    assert ok_clear.status_code == 200
    assert ok_clear.json()["deleted_count"] >= 1
    assert len(c_adm.get("/api/admin/backups/").json()["results"]) == 0
    assert Event.objects.filter(name="Live Event After Wipe").exists()
