"""Regression tests for zero-seed clean startup, wipe clearing all fields, and sanitized error responses."""

from __future__ import annotations

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from apps.accounts.models import User, UserRole
from apps.masterdata.models import CertificateField, FieldCategory
from tests.helpers import create_mfa_admin, reauth_with_totp


@pytest.mark.django_db
def test_clean_startup_has_zero_auto_seeded_fields_and_wipe_clears_all_fields() -> None:
    admin, secret = create_mfa_admin("clean_adm", "StrongAdm!2026")
    c_adm = APIClient()
    c_adm.force_authenticate(user=admin)

    # Fresh database must not auto-seed certificate fields or categories on GET
    assert c_adm.get("/api/admin/fields/").json()["results"] == []
    assert c_adm.get("/api/admin/field-categories/").json()["results"] == []
    assert CertificateField.objects.count() == 0
    assert FieldCategory.objects.count() == 0

    # Explicit field creation still lazily ensures custom-fields category cleanly
    created = c_adm.post("/api/admin/fields/", {"key": "PROJECT_NAME", "label": "Project Name"}, format="json")
    assert created.status_code == 201
    assert CertificateField.objects.count() == 1

    # Server wipe clears ALL fields & categories while preserving existing Admins identically
    reauth_with_totp(c_adm, "StrongAdm!2026", secret)
    wipe = c_adm.post(
        "/api/admin/master-records/wipe-all/",
        {"dry_run": False, "confirm_phrase": "WIPE ALL DATA", "reason": "Fresh start test"},
        format="json",
    )
    assert wipe.status_code == 200
    assert CertificateField.objects.count() == 0
    assert FieldCategory.objects.count() == 0
    assert User.objects.filter(username="clean_adm", role=UserRole.ADMIN, is_active=True).exists()


@pytest.mark.django_db
def test_error_sanitization_strips_internal_paths_and_keys(monkeypatch) -> None:
    admin, _ = create_mfa_admin("san_adm", "StrongAdm!2026")
    c_adm = APIClient()
    c_adm.force_authenticate(user=admin)

    # Anonymous portal context cleanly returns authenticated=False without requiring erroring auth probes
    anon = APIClient()
    ctx = anon.get("/api/portal/context/")
    assert ctx.status_code == 200
    assert ctx.json()["authenticated"] is False

    # Unexpected internal upload errors never leak raw exception text, paths, or secret names
    def _boom_wb(*args, **kwargs):
        raise RuntimeError("/opt/unicert/secrets/MASTER_KEY=leaked_value failed")

    monkeypatch.setattr("apps.masterdata.views.store_encrypted_workbook", _boom_wb)
    up_wb = c_adm.post(
        "/api/admin/workbooks/",
        {"file": SimpleUploadedFile("bad.xlsx", b"not-excel")},
        format="multipart",
    )
    assert up_wb.status_code == 400
    body_wb = up_wb.content.decode("utf-8")
    assert "MASTER_KEY" not in body_wb and "/opt/unicert" not in body_wb and "leaked_value" not in body_wb

    def _boom_tpl(*args, **kwargs):
        raise RuntimeError("psycopg /var/lib/unicert/internal.key traceback")

    monkeypatch.setattr("apps.certificates.views.inspect_and_store_template", _boom_tpl)
    up_tpl = c_adm.post(
        "/api/admin/templates/",
        {"file": SimpleUploadedFile("bad.pdf", b"not-pdf")},
        format="multipart",
    )
    assert up_tpl.status_code == 400
    body_tpl = up_tpl.content.decode("utf-8")
    assert "/var/lib/unicert" not in body_tpl and "psycopg" not in body_tpl
