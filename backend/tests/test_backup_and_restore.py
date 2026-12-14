"""Tests for encrypted backup creation, checksum verification, and clean-environment restoration."""

from __future__ import annotations

from pathlib import Path

import pytest

from apps.accounts.storage_backend import private_storage
from apps.audit.backup_service import create_encrypted_portal_backup, restore_encrypted_portal_backup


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
