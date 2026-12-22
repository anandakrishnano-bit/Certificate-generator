"""Tests for /api/events/pulse/, public-tunnel LAN-only guard on Server Ops, and exact PDF alignment diagnostics."""

from __future__ import annotations

import io
import pymupdf as fitz
import pytest
from rest_framework.test import APIClient

from apps.accounts.models import User, UserRole
from apps.certificates.models import CertificateType, WorkerHeartbeat
from apps.certificates.pdf_service import inspect_and_store_template, render_template_preview_png
from apps.masterdata.models import StudentMasterRecord
from tests.helpers import create_mfa_admin


def _make_aligned_template_pdf() -> bytes:
    doc = fitz.open()
    page = doc.new_page(width=842, height=595)
    page.draw_rect(fitz.Rect(24, 24, 818, 571), color=(0.12, 0.35, 0.58), width=2)
    page.insert_textbox(fitz.Rect(60, 70, 782, 110), "UNIVERSITY CERTIFICATE BOARD", fontsize=22, fontname="helv", align=fitz.TEXT_ALIGN_CENTER)
    page.insert_textbox(fitz.Rect(100, 195, 742, 245), "{{STUDENT_NAME}}", fontsize=26, fontname="helv", align=fitz.TEXT_ALIGN_CENTER)
    page.insert_textbox(fitz.Rect(140, 260, 702, 290), "{{REGISTER_NUMBER}}", fontsize=13, fontname="helv", align=fitz.TEXT_ALIGN_CENTER)
    page.insert_textbox(fitz.Rect(120, 305, 722, 340), "{{DEPARTMENT}}", fontsize=14, fontname="helv", align=fitz.TEXT_ALIGN_CENTER)
    page.insert_textbox(fitz.Rect(80, 480, 420, 510), "Cert No: {{CERTIFICATE_NUMBER}}", fontsize=11, fontname="helv", align=fitz.TEXT_ALIGN_LEFT)
    buf = io.BytesIO()
    doc.save(buf)
    doc.close()
    return buf.getvalue()


@pytest.mark.django_db
def test_pulse_endpoint_and_public_tunnel_blocks_server_ops() -> None:
    admin, _ = create_mfa_admin(username="pulse_adm", password="StrongAdm!2026")
    stu = User.objects.create_user(username="pulse_stu", password="StrongStu!2026", role=UserRole.STUDENT)

    anon = APIClient()
    assert anon.get("/api/events/pulse/").status_code == 403

    c_stu = APIClient()
    c_stu.force_authenticate(user=stu)
    rp_stu = c_stu.get("/api/events/pulse/")
    assert rp_stu.status_code == 200
    assert rp_stu.json()["role"] == "STUDENT"
    assert "open_incidents" not in rp_stu.json()

    c_adm = APIClient()
    c_adm.force_authenticate(user=admin)
    rp_adm = c_adm.get("/api/events/pulse/")
    assert rp_adm.status_code == 200
    assert "open_incidents" in rp_adm.json()

    # Private LAN/loopback can access host hardware telemetry & OS logs
    assert c_adm.get("/api/admin/server-ops/telemetry/", REMOTE_ADDR="10.0.0.15").status_code == 200
    assert c_adm.get("/api/admin/system-metrics/", REMOTE_ADDR="127.0.0.1").status_code == 200

    # Online Admins can monitor app metrics, app service health, and incidents over HTTPS tunnel,
    # while host hardware telemetry, SSH/sys logs, and host control remain BLOCKED (403) on public visitors!
    WorkerHeartbeat.objects.create(worker_id="w-test-1", jobs_processed=3)
    assert c_adm.get("/api/admin/system-metrics/", REMOTE_ADDR="198.51.100.22", HTTP_CF_CONNECTING_IP="203.0.113.55").status_code == 200
    assert c_adm.get("/api/admin/app-services/", REMOTE_ADDR="127.0.0.1", HTTP_CF_CONNECTING_IP="203.0.113.55").status_code == 200
    assert c_adm.get("/api/admin/server-ops/incidents/", REMOTE_ADDR="127.0.0.1", HTTP_CF_CONNECTING_IP="203.0.113.55").status_code == 200
    assert c_adm.get("/api/admin/server-ops/telemetry/", REMOTE_ADDR="127.0.0.1", HTTP_CF_CONNECTING_IP="203.0.113.55").status_code == 403
    assert c_adm.get("/api/admin/server-ops/logs/", REMOTE_ADDR="127.0.0.1", HTTP_CF_CONNECTING_IP="203.0.113.55").status_code == 403
    assert c_adm.post("/api/admin/server-ops/control/", {"action": "reload_nginx"}, format="json", HTTP_CF_CONNECTING_IP="203.0.113.55").status_code == 403


@pytest.mark.django_db
def test_exact_pdf_alignment_side_by_side_preview_and_overlap_checks() -> None:
    admin, _ = create_mfa_admin(username="pdf_adm", password="StrongAdm!2026")
    tpl = inspect_and_store_template(_make_aligned_template_pdf(), "aligned.pdf", "Aligned Test", admin)

    # Test short name
    short_prev = render_template_preview_png(
        template=tpl,
        values_by_key={
            "STUDENT_NAME": "Li Wei",
            "REGISTER_NUMBER": "9924001",
            "DEPARTMENT": "CSE",
            "CERTIFICATE_NUMBER": "UNIV/CSE/2026 001",
        },
    )
    assert short_prev["original_png_base64"]
    assert short_prev["preview_png_base64"]
    assert short_prev["can_generate"] is True
    assert short_prev["fixed_elements_preserved"] is True
    assert short_prev["overlap_warnings"] == []

    # 1. Verify strict overflow detection when box is narrowed to 360pt at min_font_size=11.7pt
    for r in tpl.placeholders_json:
        if r["key"] == "STUDENT_NAME":
            r["vertical_align"] = "middle"
            r["available_width"] = 360

    long_vals = {
        "STUDENT_NAME": "Thiruvengadam Venkatasubramanian Krishnamoorthy Álvarez-Núñez",
        "REGISTER_NUMBER": "9924004103-HONORS-2026-EXTENDED",
        "DEPARTMENT": "Electronics, Communication, Robotics and Intelligent Systems Engineering",
        "CERTIFICATE_NUMBER": "UNIV/ECE/SUMMIT/2026 099",
    }
    narrow_prev = render_template_preview_png(template=tpl, values_by_key=long_vals)
    assert narrow_prev["can_generate"] is False
    assert len(narrow_prev["overflow_errors"]) >= 1

    # 2. Verify auto-sizing & zero overlap when box has standard 520pt width
    for r in tpl.placeholders_json:
        if r["key"] == "STUDENT_NAME":
            r["available_width"] = 520

    long_prev = render_template_preview_png(template=tpl, values_by_key=long_vals)
    assert long_prev["can_generate"] is True
    assert long_prev["chosen_font_sizes"]["STUDENT_NAME"] < 26.0
    assert long_prev["overlap_warnings"] == []


def test_quick_tunnel_settings_toggle() -> None:
    """Verify production.py permits .trycloudflare.com ONLY when ENABLE_QUICK_TUNNEL=true."""
    import base64
    import os
    import subprocess
    import sys

    env_base = os.environ.copy()
    env_base["DJANGO_SECRET_KEY"] = "test-only-secret-key-at-least-50-chars-long-0123456789"
    env_base["MASTER_KEY_ENCRYPTION_KEY_B64"] = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")
    env_base["DATABASE_URL"] = "postgresql://u:p@127.0.0.1:5432/db"

    code = (
        "import importlib, config.settings.production as p; "
        "importlib.reload(p); "
        "print('.trycloudflare.com' in p.ALLOWED_HOSTS, 'https://*.trycloudflare.com' in p.CSRF_TRUSTED_ORIGINS)"
    )

    env_off = {**env_base, "ENABLE_QUICK_TUNNEL": "false"}
    res_off = subprocess.run([sys.executable, "-c", code], env=env_off, capture_output=True, text=True, check=True)
    assert res_off.stdout.strip().endswith("False False")

    env_on = {**env_base, "ENABLE_QUICK_TUNNEL": "true"}
    res_on = subprocess.run([sys.executable, "-c", code], env=env_on, capture_output=True, text=True, check=True)
    assert res_on.stdout.strip().endswith("True True")


@pytest.mark.django_db
def test_pulse_cert_config_sig_and_stale_question_version_rejected() -> None:
    admin, _ = create_mfa_admin(username="qsync_adm", password="StrongAdm!2026")
    stu = User.objects.create_user(
        username="QSYNC901",
        password="StrongStu!2026",
        role=UserRole.STUDENT,
        registration_number="QSYNC901",
        full_name="Question Sync Student",
        department="CSE",
    )
    StudentMasterRecord.objects.create(
        registration_number="QSYNC901",
        full_name="Question Sync Student",
        department="CSE",
        is_valid=True,
    )
    ct = CertificateType.objects.create(name="Completion Sync", category="Academic", is_enabled=True)

    c_stu = APIClient()
    c_stu.force_authenticate(user=stu)
    sig_before = c_stu.get("/api/events/pulse/").json().get("cert_config_sig")

    c_adm = APIClient()
    c_adm.force_authenticate(user=admin)
    upd = c_adm.post(
        f"/api/admin/certificate-types/{ct.id}/questions/",
        {
            "questions": [
                {
                    "question_text": "Days participated",
                    "answer_type": "number",
                    "is_required": True,
                }
            ]
        },
        format="json",
    )
    assert upd.status_code == 200
    new_ver = upd.json()["question_version"]
    q_id = upd.json()["questions"][0]["id"]

    sig_after = c_stu.get("/api/events/pulse/").json().get("cert_config_sig")
    assert sig_after != sig_before

    # Submitting with an outdated question_version returns 409 questions_updated
    stale = c_stu.post(
        "/api/student/requests/",
        {"certificate_type_id": str(ct.id), "answers": [], "question_version": 1},
        format="json",
    )
    assert stale.status_code == 409
    assert stale.json().get("code") == "questions_updated"

    # Submitting with current question_version and numeric 0 succeeds cleanly
    ok = c_stu.post(
        "/api/student/requests/",
        {
            "certificate_type_id": str(ct.id),
            "question_version": new_ver,
            "answers": [{"question_id": q_id, "order": 1, "question_text": "Days participated", "answer": 0}],
        },
        format="json",
    )
    assert ok.status_code == 201

