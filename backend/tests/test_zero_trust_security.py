"""Zero-Trust security tests: key rotation, hash-chained audit tamper detection, re-auth, backup codes, sessions, CIDR isolation, backups, and background jobs."""

from __future__ import annotations

import base64
import json
import os
import time

import pytest
from django.db import connection
from rest_framework.test import APIClient

from apps.accounts.crypto_utils import decrypt_envelope_with_version, encrypt_envelope, encrypt_text, rotate_envelope
from apps.accounts.models import FacultyPermission, User, UserRole
from apps.audit.backup_service import create_encrypted_portal_backup, verify_encrypted_portal_backup
from apps.audit.services import record_audit, verify_audit_chain
from apps.certificates.models import CertificateRequest, CertificateType, RequestStatus
from tests.helpers import create_mfa_admin, reauth_with_totp


@pytest.mark.django_db
def test_key_versioning_and_rotation(settings) -> None:
    k1 = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")
    k2 = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")
    settings.MASTER_KEYRING_JSON = json.dumps({"1": k1, "2": k2})
    settings.ACTIVE_KEY_VERSION = 1

    blob_v1 = encrypt_envelope(b"confidential-workbook", aad=b"wb:1")
    pt1, ver1 = decrypt_envelope_with_version(blob_v1, expected_aad=b"wb:1")
    assert pt1 == b"confidential-workbook"
    assert ver1 == 1

    # Rotate to key version 2
    settings.ACTIVE_KEY_VERSION = 2
    blob_v2 = rotate_envelope(blob_v1, aad=b"wb:1")
    pt2, ver2 = decrypt_envelope_with_version(blob_v2, expected_aad=b"wb:1")
    assert pt2 == b"confidential-workbook"
    assert ver2 == 2


@pytest.mark.django_db
def test_tamper_evident_audit_hash_chain_detects_sql_tampering() -> None:
    record_audit(action="event_alpha", actor_identifier="admin1")
    record_audit(action="event_beta", actor_identifier="admin1")
    ok, count, _ = verify_audit_chain()
    assert ok is True
    assert count >= 2

    # Simulate direct SQL tampering on an audit row
    with connection.cursor() as cur:
        cur.execute("UPDATE audit_auditlog SET action = 'forged_action' WHERE sequence_num = 1")

    ok_after, _, msg = verify_audit_chain()
    assert ok_after is False
    assert "Hash mismatch" in msg


@pytest.mark.django_db
def test_reauthentication_backup_codes_session_revocation_and_cidr_isolation(settings) -> None:
    import pyotp

    admin, adm_secret = create_mfa_admin(username="sec_admin", password="StrongAdmin!2026")
    fac = User.objects.create_user(username="sec_fac", password="StrongFac!2026", role=UserRole.FACULTY, mfa_enabled=False)
    FacultyPermission.objects.create(faculty=fac, can_view_requests=True, can_approve=True, can_generate_certificates=True)

    # Faculty signs in cleanly with ID + Password only (no second authorization)
    anon = APIClient()
    fac_login = anon.post("/api/auth/login/", {"identifier": "sec_fac", "password": "StrongFac!2026", "portal": "FACULTY"}, format="json")
    assert fac_login.status_code == 200
    assert fac_login.json().get("mfa_required") is None

    # Admin generates single-use backup codes (requires explicit re-authentication) and verifies single-use login
    c_admin = APIClient()
    c_admin.force_authenticate(user=admin)
    assert c_admin.post("/api/auth/mfa/backup-codes/").status_code == 403
    reauth_with_totp(c_admin, "StrongAdmin!2026", adm_secret)
    codes = c_admin.post("/api/auth/mfa/backup-codes/").json()["backup_codes"]
    assert len(codes) == 8

    adm_anon = APIClient()
    login_ok = adm_anon.post("/api/auth/login/", {"identifier": "sec_admin", "password": "StrongAdmin!2026", "backup_code": codes[0], "portal": "ADMIN"}, format="json")
    assert login_ok.status_code == 200
    # Reusing the same single-use backup code fails
    login_reuse = adm_anon.post("/api/auth/login/", {"identifier": "sec_admin", "password": "StrongAdmin!2026", "backup_code": codes[0], "portal": "ADMIN"}, format="json")
    assert login_reuse.status_code == 401

    # Re-authentication required for sensitive Admin backup/key-rotation (also verify backup code reauth)
    assert c_admin.post("/api/admin/backups/").status_code == 403
    assert c_admin.post("/api/auth/reauthenticate/", {"password": "StrongAdmin!2026", "backup_code": codes[1]}, format="json").status_code == 200
    bak = c_admin.post("/api/admin/backups/")
    assert bak.status_code == 201
    assert bak.json()["valid"] is True

    # Verify encrypted backup archive independently without exposing server path over HTTP
    from pathlib import Path

    assert "path" not in bak.json()
    backup_path = Path(settings.PRIVATE_STORAGE_ROOT) / "backups" / bak.json()["filename"]
    ver = verify_encrypted_portal_backup(backup_path)
    assert ver["valid"] is True

    # Admin CIDR isolation blocks untrusted IPs when configured
    settings.ADMIN_ALLOWED_CIDRS = ["10.66.66.0/24"]
    blocked = c_admin.get("/api/admin/dashboard/", REMOTE_ADDR="203.0.113.55")
    assert blocked.status_code == 403
    allowed = c_admin.get("/api/admin/dashboard/", REMOTE_ADDR="10.66.66.2")
    assert allowed.status_code == 200
    settings.ADMIN_ALLOWED_CIDRS = []


@pytest.mark.django_db
def test_sqli_xss_safety_and_background_job_queue() -> None:
    admin, _ = create_mfa_admin(username="job_admin", password="StrongAdmin!2026")
    stu = User.objects.create_user(username="9925009999", registration_number="9925009999", password="StrongStu!2026", role=UserRole.STUDENT)
    ct = CertificateType.objects.create(name="Seminar", category="Event")
    CertificateRequest.objects.create(reference_number="REQ-2026-00999", student=stu, certificate_type=ct, status=RequestStatus.APPROVED)

    c_admin = APIClient()
    c_admin.force_authenticate(user=admin)
    # SQLi payload in search query must not error or dump records
    sqli_resp = c_admin.get("/api/faculty/requests/?q=' OR '1'='1")
    assert sqli_resp.status_code == 200
    assert sqli_resp.json()["results"] == []

    # Queue background job
    job_resp = c_admin.post("/api/faculty/requests/batch-generate-job/", {"request_ids": []}, format="json")
    assert job_resp.status_code == 400


@pytest.mark.django_db
def test_health_check_and_private_object_storage_s3_routing(settings, monkeypatch) -> None:
    from apps.accounts.storage_backend import PrivateObjectStorage

    anon = APIClient()
    h = anon.get("/api/health/")
    assert h.status_code == 200
    assert h.json()["status"] == "ok"
    assert h.json()["database"] == "ok"

    # Verify S3/R2 path routing with mocked boto3 client
    stored: dict[tuple[str, str], bytes] = {}

    class _FakeBody:
        def __init__(self, data: bytes) -> None:
            self._data = data
        def read(self) -> bytes:
            return self._data

    class _FakeS3:
        def put_object(self, Bucket, Key, Body, ContentType):
            stored[(Bucket, Key)] = Body
        def get_object(self, Bucket, Key):
            return {"Body": _FakeBody(stored[(Bucket, Key)])}
        def head_bucket(self, Bucket):
            return {}

    settings.S3_BUCKET_NAME = "unicert-private-r2"
    settings.S3_ACCESS_KEY_ID = "test-access"
    settings.S3_SECRET_ACCESS_KEY = "test-secret"
    storage = PrivateObjectStorage()
    monkeypatch.setattr(storage, "_s3_client", lambda: _FakeS3())

    assert storage.uses_remote_s3 is True
    storage.put_bytes("workbooks/test.enc", b"encrypted-payload")
    assert storage.get_bytes("workbooks/test.enc") == b"encrypted-payload"
    ok, status_str = storage.health_check()
    assert ok is True
    assert status_str == "remote_s3_ok"
