"""Encrypted backup creation, verification, retention, and restoration for DB, workbooks, templates, and certificates."""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.management import call_command
from django.db import connections

from apps.accounts.crypto_utils import decrypt_envelope, encrypt_envelope
from apps.accounts.storage_backend import private_storage

_STAMP_RE = re.compile(r"unicert_backup_(\d{8}_\d{6})\.ucbak$")


def _dump_database_entries(zf: zipfile.ZipFile, file_hashes: dict[str, str]) -> str:
    db_cfg = settings.DATABASES["default"]
    engine = str(db_cfg.get("ENGINE", ""))

    if "sqlite3" in engine:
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
            return "sqlite"
        return "sqlite_missing"

    if "postgresql" in engine and shutil.which("pg_dump"):
        with tempfile.NamedTemporaryFile(suffix=".pgdump", delete=False) as tmp:
            tmp_path = Path(tmp.name)
        try:
            env = os.environ.copy()
            if db_cfg.get("PASSWORD"):
                env["PGPASSWORD"] = str(db_cfg["PASSWORD"])
            cmd = [
                "pg_dump",
                "--format=custom",
                "--no-owner",
                "--no-privileges",
                "-h",
                str(db_cfg.get("HOST") or "127.0.0.1"),
                "-p",
                str(db_cfg.get("PORT") or 5432),
                "-U",
                str(db_cfg.get("USER") or "postgres"),
                "-f",
                str(tmp_path),
                str(db_cfg.get("NAME") or ""),
            ]
            proc = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=120)
            if proc.returncode == 0 and tmp_path.exists():
                db_bytes = tmp_path.read_bytes()
                zf.writestr("database.pgdump", db_bytes)
                file_hashes["database.pgdump"] = hashlib.sha256(db_bytes).hexdigest()
                return "pg_dump"
        finally:
            tmp_path.unlink(missing_ok=True)

    # Portable Django JSON fixture fallback (safe when pg_dump is unavailable)
    buf = io.StringIO()
    call_command(
        "dumpdata",
        "--natural-foreign",
        "--natural-primary",
        "--exclude=sessions.session",
        "--exclude=contenttypes",
        stdout=buf,
    )
    db_bytes = buf.getvalue().encode("utf-8")
    zf.writestr("database.json", db_bytes)
    file_hashes["database.json"] = hashlib.sha256(db_bytes).hexdigest()
    return "django_json"


def _prune_old_backups(backup_dir: Path, retain_days: int) -> int:
    cutoff = datetime.now(timezone.utc) - timedelta(days=retain_days)
    removed = 0
    for p in backup_dir.glob("unicert_backup_*.ucbak"):
        mtime = datetime.fromtimestamp(p.stat().st_mtime, tz=timezone.utc)
        if mtime < cutoff:
            p.unlink(missing_ok=True)
            removed += 1
    return removed


def create_encrypted_portal_backup(retain_days: int | None = None) -> dict[str, Any]:
    """Create and verify an AES-256-GCM encrypted backup archive outside the web root."""
    private_root = Path(settings.PRIVATE_STORAGE_ROOT)
    backup_dir = private_root / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    target = backup_dir / f"unicert_backup_{stamp}.ucbak"

    file_hashes: dict[str, str] = {}
    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        db_mode = _dump_database_entries(zf, file_hashes)

        # Encrypted workbooks, templates, issued PDFs, attachments, and audit mirror
        if private_storage.uses_remote_s3:
            client = private_storage._s3_client()
            paginator = client.get_paginator("list_objects_v2")
            for sub in ("workbooks", "templates", "issued", "attachments", "audit_chain"):
                for page in paginator.paginate(Bucket=private_storage.bucket, Prefix=f"{sub}/"):
                    for obj in page.get("Contents", []):
                        key = obj["Key"]
                        data = private_storage.get_bytes(key)
                        zf.writestr(key, data)
                        file_hashes[key] = hashlib.sha256(data).hexdigest()
        else:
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
            "version": 2,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "db_mode": db_mode,
            "files": file_hashes,
        }
        zf.writestr("manifest.json", json.dumps(manifest, indent=2))

    aad = f"portal-backup:{stamp}".encode("utf-8")
    encrypted_blob = encrypt_envelope(zip_buf.getvalue(), aad=aad)
    target.write_bytes(encrypted_blob)

    ver = verify_encrypted_portal_backup(target, aad=aad)
    if not ver["valid"]:
        target.unlink(missing_ok=True)
        raise RuntimeError(f"Backup verification failed: {ver['error']}")

    pruned = _prune_old_backups(backup_dir, retain_days) if retain_days and retain_days > 0 else 0
    return {"path": str(target), "filename": target.name, "db_mode": db_mode, "pruned_count": pruned, **ver}


def _resolve_backup_aad(path: Path, aad: bytes | None) -> bytes | None:
    if aad is not None:
        return aad
    m = _STAMP_RE.search(path.name)
    if m:
        return f"portal-backup:{m.group(1)}".encode("utf-8")
    return None


def verify_encrypted_portal_backup(backup_path: Path | str, aad: bytes | None = None) -> dict[str, Any]:
    path = Path(backup_path)
    if not path.exists():
        return {"valid": False, "error": "Backup file not found."}
    resolved_aad = _resolve_backup_aad(path, aad)
    try:
        zip_bytes = decrypt_envelope(path.read_bytes(), expected_aad=resolved_aad)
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
                "db_mode": manifest.get("db_mode", "unknown"),
                "file_count": len(files),
            }
    except Exception:
        return {"valid": False, "error": "Backup archive integrity verification failed."}


def restore_encrypted_portal_backup(
    backup_path: Path | str,
    *,
    target_storage_root: Path | str | None = None,
    target_sqlite_path: Path | str | None = None,
    restore_db: bool = False,
    aad: bytes | None = None,
) -> dict[str, Any]:
    """Verify, decrypt, and restore private storage files (and optionally DB) into target directories."""
    path = Path(backup_path)
    ver = verify_encrypted_portal_backup(path, aad=aad)
    if not ver["valid"]:
        raise RuntimeError(f"Refusing to restore invalid backup: {ver['error']}")

    resolved_aad = _resolve_backup_aad(path, aad)
    zip_bytes = decrypt_envelope(path.read_bytes(), expected_aad=resolved_aad)
    out_root = Path(target_storage_root or settings.PRIVATE_STORAGE_ROOT)
    out_root.mkdir(parents=True, exist_ok=True)

    restored_files = 0
    db_restored = False
    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        for rel in manifest.get("files", {}).keys():
            if rel in ("database.sqlite", "database.pgdump", "database.json"):
                if restore_db and rel == "database.sqlite" and target_sqlite_path:
                    dest_db = Path(target_sqlite_path)
                    dest_db.parent.mkdir(parents=True, exist_ok=True)
                    dest_db.write_bytes(zf.read(rel))
                    db_restored = True
                elif (
                    restore_db
                    and rel == "database.pgdump"
                    and "postgresql" in str(settings.DATABASES["default"].get("ENGINE", ""))
                    and shutil.which("pg_restore")
                ):
                    db_cfg = settings.DATABASES["default"]
                    with tempfile.NamedTemporaryFile(suffix=".pgdump", delete=False) as tmp:
                        tmp.write(zf.read(rel))
                        tmp_path = Path(tmp.name)
                    try:
                        connections.close_all()
                        env = os.environ.copy()
                        if db_cfg.get("PASSWORD"):
                            env["PGPASSWORD"] = str(db_cfg["PASSWORD"])
                        cmd = [
                            "pg_restore",
                            "--clean",
                            "--if-exists",
                            "--no-owner",
                            "--no-privileges",
                            "-h",
                            str(db_cfg.get("HOST") or "127.0.0.1"),
                            "-p",
                            str(db_cfg.get("PORT") or 5432),
                            "-U",
                            str(db_cfg.get("USER") or "postgres"),
                            "-d",
                            str(db_cfg.get("NAME") or ""),
                            str(tmp_path),
                        ]
                        proc = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=180)
                        if proc.returncode != 0:
                            raise RuntimeError(f"PostgreSQL restore failed: {(proc.stderr or proc.stdout).strip()}")
                        db_restored = True
                    finally:
                        tmp_path.unlink(missing_ok=True)
                elif restore_db and rel == "database.json":
                    with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as tmp:
                        tmp.write(zf.read(rel))
                        tmp_path = Path(tmp.name)
                    try:
                        call_command("loaddata", str(tmp_path))
                        db_restored = True
                    finally:
                        tmp_path.unlink(missing_ok=True)
                elif restore_db and rel == "database.sqlite" and "sqlite3" in str(settings.DATABASES["default"].get("ENGINE", "")):
                    dest_db = Path(settings.DATABASES["default"]["NAME"])
                    connections.close_all()
                    dest_db.parent.mkdir(parents=True, exist_ok=True)
                    dest_db.write_bytes(zf.read(rel))
                    db_restored = True
                continue

            # Strict relative-path containment before S3 fallback
            out_resolved = out_root.resolve()
            dest = (out_root / rel).resolve()
            if not dest.is_relative_to(out_resolved) or dest == out_resolved:
                raise ValueError("Unsafe archive entry rejected.")
            if private_storage.uses_remote_s3 and target_storage_root is None:
                private_storage.put_bytes(rel, zf.read(rel))
                restored_files += 1
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(zf.read(rel))
                restored_files += 1

    return {
        "valid": True,
        "restored_files": restored_files,
        "db_restored": db_restored,
        "target_storage_root": str(out_root),
    }
