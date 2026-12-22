from pathlib import Path

import fitz
import pytest

from apps.accounts.models import User, UserRole
from apps.certificates.pdf_service import (
    inspect_and_store_template,
    render_template_pdf_bytes,
    render_template_preview_png,
)


def _font_path(name: str) -> Path:
    return Path(__file__).resolve().parents[1] / "assets" / "fonts" / name


def _build_canva_overlap_pdf() -> bytes:
    """Build a landscape PDF mimicking tight Canva typography, inline phrases, and signature rule."""
    doc = fitz.open()
    page = doc.new_page(width=841.89, height=595.28)
    pw = float(page.rect.width)

    gv = fitz.Font(fontfile=str(_font_path("GreatVibes-Regular.ttf")))
    cg = fitz.Font(fontfile=str(_font_path("CormorantGaramond-Regular.ttf")))
    mm = fitz.Font(fontfile=str(_font_path("Montserrat-Medium.ttf")))

    def draw_centered(txt: str, y: float, font: fitz.Font, sz: float) -> None:
        w = font.text_length(txt, fontsize=sz)
        tw = fitz.TextWriter(page.rect)
        tw.append(fitz.Point((pw - w) / 2.0, y), txt, font=font, fontsize=sz)
        tw.write_text(page, color=(0.1, 0.1, 0.12))

    # Title + student display name + inline parenthesized reg number
    draw_centered("Certificate of Appreciation", 208.33, cg, 45.0)
    draw_centered("{{STUDENT_NAME}}", 279.0, gv, 44.0)
    draw_centered("({{REGISTER_NUMBER}})", 311.25, gv, 12.08)

    # Tightly spaced 18pt Cormorant Garamond lines (19.5pt step causes bbox vertical overlap)
    draw_centered("of {{SECTION}} for successfully completing the", 344.03, cg, 18.0)
    draw_centered("{{HACKATHON_ROLE}} for {{INTERNSHIP_DAYS}},", 363.53, cg, 18.0)
    draw_centered("showcasing excellence in understanding {{PROJECT_TITLE}}.", 383.03, cg, 18.0)

    # Signature line around x=145..359 (mid 252), with {{MENTOR_NAME}} above rule and 'Mentor' below
    sig_mid = 252.0
    m_tok = "{{MENTOR_NAME}}"
    mw = mm.text_length(m_tok, fontsize=11.72)
    tw_m = fitz.TextWriter(page.rect)
    tw_m.append(fitz.Point(sig_mid - mw / 2.0, 483.91), m_tok, font=mm, fontsize=11.72)
    tw_m.write_text(page, color=(0.1, 0.1, 0.12))

    page.draw_line(fitz.Point(145.0, 489.0), fitz.Point(359.0, 489.0), color=(0.45, 0.38, 0.2), width=1.0)

    lbl = "Mentor"
    lw = mm.text_length(lbl, fontsize=11.72)
    tw_l = fitz.TextWriter(page.rect)
    tw_l.append(fitz.Point(sig_mid - lw / 2.0, 503.77), lbl, font=mm, fontsize=11.72)
    tw_l.write_text(page, color=(0.1, 0.1, 0.12))

    # Two-column footer on same baseline to verify horizontal column separation
    tw_f = fitz.TextWriter(page.rect)
    tw_f.append(fitz.Point(120.0, 540.0), "Date: {{ISSUE_DATE}}", font=mm, fontsize=10.5)
    tw_f.append(fitz.Point(560.0, 540.0), "Coordinator: {{COORDINATOR_NAME}}", font=mm, fontsize=10.5)
    tw_f.write_text(page, color=(0.1, 0.1, 0.12))

    pdf_bytes = doc.tobytes()
    doc.close()
    return pdf_bytes


@pytest.mark.django_db
def test_overlapping_inline_lines_fonts_and_signature_centering():
    admin = User.objects.create_user(
        username="ADMIN_PDF_TEST",
        full_name="PDF Test Admin",
        role=UserRole.ADMIN,
        is_staff=True,
        is_superuser=True,
    )
    raw_pdf = _build_canva_overlap_pdf()
    tpl = inspect_and_store_template(raw_pdf, "canva_appreciation.pdf", "Canva Appreciation", admin)

    rules_by_key = {r["key"]: r for r in tpl.placeholders_json}
    assert rules_by_key["MENTOR_NAME"]["align"] == "center"
    mentor_mid = (rules_by_key["MENTOR_NAME"]["x0"] + rules_by_key["MENTOR_NAME"]["x1"]) / 2.0
    assert abs(mentor_mid - 252.0) <= 5.0
    assert "montserrat" in rules_by_key["MENTOR_NAME"]["font_family"].lower()
    assert "great vibes" in rules_by_key["STUDENT_NAME"]["font_family"].lower()
    assert "cormorant" in rules_by_key["SECTION"]["font_family"].lower()

    values = {
        "STUDENT_NAME": "Aarav Nair",
        "REGISTER_NUMBER": "9925009001",
        "SECTION": "A",
        "HACKATHON_ROLE": "Winner",
        "INTERNSHIP_DAYS": "24 days",
        "PROJECT_TITLE": "Smart Campus Energy Monitor",
        "MENTOR_NAME": "Dr. T. Ganesh",
        "ISSUE_DATE": "2026-12-22",
        "COORDINATOR_NAME": "Prof. K. Sharma",
    }

    prev = render_template_preview_png(tpl, values)
    assert prev["can_generate"] is True
    assert prev["overflow_errors"] == []
    assert prev["overlap_warnings"] == []
    assert prev["font_substitutions"] == []

    pdf_bytes, _, ov, diag = render_template_pdf_bytes(
        tpl, values, fail_on_overflow=True, return_diagnostics=True
    )
    assert ov == []
    assert diag["overlap_warnings"] == []
    assert diag["font_substitutions"] == []

    out = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        p = out[0]
        pw = float(p.rect.width)
        full_text = p.get_text("text")
        assert "{{" not in full_text and "}}" not in full_text
        assert "Certificate of Appreciation" in full_text
        assert "Aarav Nair" in full_text
        assert "(9925009001)" in full_text
        assert "of A for successfully completing the" in full_text
        assert "Winner for 24 days," in full_text
        assert "showcasing excellence in understanding Smart Campus Energy Monitor." in full_text
        assert "Dr. T. Ganesh" in full_text
        assert "Mentor" in full_text
        assert "Date: 2026-12-22" in full_text
        assert "Coordinator: Prof. K. Sharma" in full_text

        # Check exact alignment midpoints for inline sentences, signature, and separated columns
        lines_seen: dict[str, tuple[float, float]] = {}
        for block in p.get_text("dict").get("blocks", []):
            for line in block.get("lines", []):
                lt = "".join(s.get("text", "") for s in line.get("spans", [])).strip()
                bx0 = min(s["bbox"][0] for s in line["spans"])
                bx1 = max(s["bbox"][2] for s in line["spans"])
                if lt:
                    lines_seen[lt] = (bx0, bx1)

        # Inline body sentences stay centered smoothly on the page
        for prefix in ("(9925009001)", "of A for successfully", "Winner for 24 days", "showcasing excellence"):
            match_key = next((k for k in lines_seen if k.startswith(prefix)), None)
            assert match_key is not None, f"Missing centered inline line starting with {prefix}"
            x0, x1 = lines_seen[match_key]
            assert abs(((x0 + x1) / 2.0) - (pw / 2.0)) <= 4.0

        # Signature value centered over Mentor label
        val_x0, val_x1 = next(v for k, v in lines_seen.items() if "Dr. T. Ganesh" in k)
        lbl_x0, lbl_x1 = next(v for k, v in lines_seen.items() if k == "Mentor")
        assert abs(((val_x0 + val_x1) / 2.0) - ((lbl_x0 + lbl_x1) / 2.0)) <= 4.0

        # Footer left/right columns remain cleanly separated
        date_x0, date_x1 = next(v for k, v in lines_seen.items() if "Date: 2026-12-22" in k)
        coord_x0, _ = next(v for k, v in lines_seen.items() if "Coordinator: Prof. K. Sharma" in k)
        assert coord_x0 - date_x1 > 100.0
    finally:
        out.close()

    # Empty optional inline placeholder collapses duplicate spaces cleanly
    blank_values = {**values, "SECTION": ""}
    pdf_blank, _, ov_blank, _ = render_template_pdf_bytes(
        tpl, blank_values, fail_on_overflow=True, return_diagnostics=True
    )
    assert ov_blank == []
    out_blank = fitz.open(stream=pdf_blank, filetype="pdf")
    try:
        txt_blank = out_blank[0].get_text("text")
        assert "of for successfully completing the" in txt_blank
        assert "of  for" not in txt_blank
    finally:
        out_blank.close()
