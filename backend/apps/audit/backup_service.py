"""Encrypted backup creation & verification for DB, master workbooks, certificates, and audit mirror."""

from __future__ import annotations

import hashlib
import io
import json
import sqlite3
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from django.conf import settings

from apps.accounts.crypto_utils import decrypt_envelope, encrypt_envelope


def create_encrypted_portal_backup() -> dict[str, Any]:
    """Create and verify an AES-256-GCM encrypted backup archive outside the web root."""
    private_root = Path(settings.PRIVATE_STORAGE_ROOT)
    backup_dir = private_root / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    target = backup_dir / f"unicert_backup_{stamp}.ucbak"

    file_hashes: dict[str, str] = {}
    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        # 1. SQLite backup if using SQLite locally
        db_cfg = settings.DATABASES["default"]
        if "sqlite3" in db_cfg["ENGINE"]:
            db_path = Path(db_cfg["NAME"])
            if db_path.exists():
                dst = sqlite3.connect(":memory:")
                src = sqlite3.connect(str(db_path))
                try:
                    src.backup(dst)
                    db_bytes = dst.serialize()
                finally:
                    src.close()
                    dst.close()
                zf.writestr("database.sqlite", db_bytes)
                file_hashes["database.sqlite"] = hashlib.sha256(db_bytes).hexdigest()

        # 2. Encrypted workbooks, templates, issued PDFs, attachments, and audit mirror
        for sub in ("workbooks", "templates", "issued", "attachments", "audit_chain"):
            sub_dir = private_root / sub
            if sub_dir.exists():
                for p in sorted(sub_dir.rglob("*")):
                    if p.is_file():
                        rel = f"{sub}/{p.relative_to(sub_dir).as_posix()}"
                        data = p.read_bytes()
                        zf.writestr(rel, data)
                        file_hashes[rel] = hashlib.sha256(data).hexdigest()

        manifest = {
            "version": 1,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "files": file_hashes,
        }
        zf.writestr("manifest.json", json.dumps(manifest, indent=2))

    aad = f"portal-backup:{stamp}".encode("utf-8")
    encrypted_blob = encrypt_envelope(zip_buf.getvalue(), aad=aad)
    target.write_bytes(encrypted_blob)

    # Verify immediately
    ver = verify_encrypted_portal_backup(target, aad=aad)
    if not ver["valid"]:
        target.unlink(missing_ok=True)
        raise RuntimeError(f"Backup verification failed: {ver['error']}")
    return {"path": str(target), "filename": target.name, **ver}


def verify_encrypted_portal_backup(backup_path: Path | str, aad: bytes | None = None) -> dict[str, Any]:
    path = Path(backup_path)
    if not path.exists():
        return {"valid": False, "error": "Backup file not found."}
    try:
        zip_bytes = decrypt_envelope(path.read_bytes(), expected_aad=aad)
        with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
            manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
            files: dict[str, str] = manifest.get("files", {})
            for rel, expected_sha in files.items():
                actual_sha = hashlib.sha256(zf.read(rel)).hexdigest()
                if actual_sha != expected_sha:
                    return {"valid": False, "error": f"Checksum mismatch for {rel}"}
            return {
                "valid": True,
                "created_at": manifest.get("created_at", ""),
                "file_count": len(files),
            }
    except Exception as exc:
        return {"valid": False, "error": str(exc)}
