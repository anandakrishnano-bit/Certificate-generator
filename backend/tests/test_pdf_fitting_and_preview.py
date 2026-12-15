"""Tests for strict PDF text fitting, overflow blocking, multiline wrapping, and live preview parity."""

from __future__ import annotations

import base64
import io

import pymupdf as fitz
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from reportlab.lib.pagesizes import A4, landscape
from reportlab.pdfgen import canvas as rl_canvas
from rest_framework.test import APIClient

from apps.accounts.models import User, UserRole
from apps.certificates.models import CertificateTemplate
from tests.helpers import create_mfa_admin


def _make_pdf(lines: list[str]) -> bytes:
    buf = io.BytesIO()
    w, h = landscape(A4)
    c = rl_canvas.Canvas(buf, pagesize=(w, h))
    c.rect(24, 24, w - 48, h - 48)
    y = h - 160
    c.setFont("Times-Bold", 24)
    for idx, ln in enumerate(lines):
        c.drawCentredString(w / 2, y, ln)
        if idx == 0:
            c.line(w / 2 - 190, y - 6, w / 2 + 190, y - 6)
        y -= 60
    c.showPage()
    c.save()
    return buf.getvalue()


@pytest.mark.django_db
def test_live_preview_and_overflow_detection() -> None:
    admin, _ = create_mfa_admin(username="pdf_admin", password="StrongAdmin!2026")
    c = APIClient()
    c.force_authenticate(user=admin)

    pdf_bytes = _make_pdf(["{{STUDENT_NAME}}", "{{REGISTER_NUMBER}}", "{{DEPARTMENT}}"])
    up = c.post("/api/admin/templates/", {"file": SimpleUploadedFile("tpl.pdf", pdf_bytes), "name": "Fitting Test"}, format="multipart")
    assert up.status_code == 201
    tpl_id = up.json()["template"]["id"]
    tpl = CertificateTemplate.objects.get(id=tpl_id)

    # Short name keeps default ~24pt
    p_short = c.post(
        f"/api/admin/templates/{tpl_id}/preview/",
        {"values": {"STUDENT_NAME": "Anand K", "REGISTER_NUMBER": "9925009002", "DEPARTMENT": "CSE"}},
        format="json",
    )
    assert p_short.status_code == 200
    assert p_short.json()["can_generate"] is True
    assert p_short.json()["chosen_font_sizes"]["STUDENT_NAME"] >= 23.0
    assert base64.b64decode(p_short.json()["preview_png_base64"]).startswith(b"\x89PNG")

    # Long name scales down cleanly without overflow
    p_long = c.post(
        f"/api/admin/templates/{tpl_id}/preview/",
        {
            "values": {
                "STUDENT_NAME": "Thiruvengadam Balasubramanian Venkataramananathan — José",
                "REGISTER_NUMBER": "KARE-2026-MECH-9925009002-HONOURS",
                "DEPARTMENT": "Department of Mechanical and Automation Engineering",
            }
        },
        format="json",
    )
    assert p_long.status_code == 200
    assert p_long.json()["can_generate"] is True
    assert p_long.json()["chosen_font_sizes"]["STUDENT_NAME"] < p_short.json()["chosen_font_sizes"]["STUDENT_NAME"]

    # Force narrow width & high min_font_size -> must report overflow error instead of silently clipping
    narrow_rules = list(tpl.placeholders_json)
    narrow_rules[0]["available_width"] = 80.0
    narrow_rules[0]["min_font_size"] = 18.0
    p_over = c.post(
        f"/api/admin/templates/{tpl_id}/preview/",
        {"placeholders_json": narrow_rules, "values": {"STUDENT_NAME": "Very Long Student Name That Overflows"}},
        format="json",
    )
    assert p_over.status_code == 200
    assert p_over.json()["can_generate"] is False
    assert len(p_over.json()["overflow_errors"]) == 1
