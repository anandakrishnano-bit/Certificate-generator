"""Native PDF template inspection, data-driven placeholder resolution, redaction, fitting, and generation."""

from __future__ import annotations

import base64
import io
import math
import os
import re
import uuid
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any

import pikepdf
import pymupdf as fitz
from django.conf import settings
from django.db import connection, transaction
from fontTools.ttLib import TTFont

from apps.accounts.crypto_utils import decrypt_envelope, encrypt_envelope
from apps.accounts.storage_backend import private_storage
from apps.certificates.models import (
    CertificateRequest,
    CertificateTemplate,
    CertificateType,
    IssuedCertificate,
    QuestionDefinition,
)
from apps.masterdata.models import CertificateField, MissingValueBehavior, StudentMasterRecord

PLACEHOLDER_RE = re.compile(r"\{\{\s*([A-Za-z0-9_]+)\s*\}\}")
PLACEHOLDER_KEY_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,79}$")
RESERVED_STUDENT_PLACEHOLDER_KEYS = frozenset(
    {
        "CERTIFICATE_NUMBER",
        "EVENT_NAME",
        "EVENT_DATE",
        "FACULTY_NAME",
        "STUDENT_NAME",
        "NAME",
        "FULL_NAME",
        "REGISTER_NUMBER",
        "REG_NO",
        "REGISTRATION_NUMBER",
        "DEPARTMENT",
        "DEPT",
        "STUDENT_EMAIL",
        "EMAIL",
        "BATCH",
        "GRADUATION_YEAR",
        "PASSOUT_YEAR",
        "GRAD_YEAR",
    }
)


def normalize_placeholder_key(raw: str) -> str:
    """Normalize admin-entered template placeholder key into UPPER_SNAKE_CASE."""
    cleaned = str(raw or "").replace("{", "").replace("}", "").strip().upper()
    cleaned = re.sub(r"[^A-Z0-9_]+", "_", cleaned)
    return cleaned.strip("_")

_FONT_ALIASES = {
    "timesnewroman": "times new roman",
    "timesnewromanpsmt": "times new roman",
    "timesnewromanps": "times new roman",
    "times": "times new roman",
    "nimbusroman": "times new roman",
    "arialmt": "arial",
    "helvetica": "arial",
    "calibri": "calibri",
    "segoeui": "segoe ui",
}

_EQUIVALENT_FAMILIES: dict[str, tuple[str, ...]] = {
    "times new roman": ("liberation serif", "nimbus roman", "dejavu serif"),
    "georgia": ("liberation serif", "dejavu serif"),
    "arial": ("liberation sans", "nimbus sans", "dejavu sans"),
    "helvetica": ("liberation sans", "nimbus sans", "dejavu sans"),
    "calibri": ("carlito", "liberation sans", "dejavu sans"),
    "segoe ui": ("liberation sans", "dejavu sans"),
    "courier new": ("liberation mono", "dejavu sans mono"),
}


def validate_pdf_upload(raw_bytes: bytes) -> None:
    """Validate uploaded PDF strictly by %PDF- magic bytes, size limit, and page count limit."""
    max_bytes = getattr(settings, "MAX_PDF_UPLOAD_BYTES", 10 * 1024 * 1024)
    if len(raw_bytes) > max_bytes:
        raise ValueError(f"PDF exceeds maximum size ({max_bytes // (1024 * 1024)} MB).")
    if not raw_bytes.lstrip().startswith(b"%PDF-"):
        raise ValueError("Invalid PDF signature.")
    doc = fitz.open(stream=raw_bytes, filetype="pdf")
    try:
        max_pages = getattr(settings, "MAX_PDF_PAGE_COUNT", 10)
        if doc.page_count == 0 or doc.page_count > max_pages:
            raise ValueError(f"PDF page count must be between 1 and {max_pages}.")
    finally:
        doc.close()


def _normalize_font(raw_name: str) -> tuple[str, bool, bool]:
    name = (raw_name or "").strip()
    if "+" in name:
        name = name.split("+", 1)[1]
    lower = name.lower()
    bold = any(t in lower for t in ("bold", "black", "heavy", "semibold", "-bd", "bdmt"))
    italic = any(t in lower for t in ("italic", "oblique", "-it"))
    cleaned = name
    for sep in ("-", ",", " "):
        if sep in cleaned:
            cleaned = cleaned.split(sep, 1)[0]
    key = "".join(c for c in cleaned.lower() if c.isalnum())
    fam = _FONT_ALIASES.get(key, cleaned)
    return fam.title() if fam.islower() else fam, bold, italic


@lru_cache(maxsize=1)
def _system_font_index() -> list[tuple[str, bool, bool, Path]]:
    entries: list[tuple[str, bool, bool, Path]] = []
    win_fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    linux_fonts = Path("/usr/share/fonts")
    for folder in (win_fonts, linux_fonts):
        try:
            if not folder.exists():
                continue
        except OSError:
            continue
        for p in folder.rglob("*.ttf"):
            try:
                tt = TTFont(str(p), fontNumber=0, lazy=True)
                fam = p.stem
                sub = "Regular"
                nt = tt.get("name")
                if nt:
                    for r in nt.names:
                        if r.nameID in (1, 16) and r.toUnicode():
                            fam = r.toUnicode().strip()
                            if r.nameID == 16:
                                break
                    for r in nt.names:
                        if r.nameID in (2, 17) and r.toUnicode():
                            sub = r.toUnicode().strip()
                            if r.nameID == 17:
                                break
                tt.close()
                sl = sub.lower()
                entries.append(
                    (
                        fam,
                        any(k in sl for k in ("bold", "black", "semibold")),
                        any(k in sl for k in ("italic", "oblique")),
                        p,
                    )
                )
            except Exception:
                continue
    return entries


def _resolve_fitz_font(family: str, bold: bool, italic: bool) -> tuple[fitz.Font, str | None]:
    """Return (fitz.Font, substituted_font_name_if_fallback)."""
    req = (family or "Times New Roman").strip()
    req_norm = _FONT_ALIASES.get(req.lower().replace(" ", ""), req.lower())
    idx = _system_font_index()
    cands = [e for e in idx if e[0].lower() == req_norm]
    substituted: str | None = None
    if not cands:
        for equiv in _EQUIVALENT_FAMILIES.get(req_norm, ()):
            cands = [e for e in idx if e[0].lower() == equiv]
            if cands:
                substituted = cands[0][0]
                break
    if not cands:
        for fb in ("liberation serif", "liberation sans", "arial", "times new roman", "segoe ui", "dejavu sans"):
            cands = [e for e in idx if e[0].lower() == fb]
            if cands:
                substituted = cands[0][0]
                break
    if cands:
        cands.sort(key=lambda e: int(e[1] == bold) + int(e[2] == italic), reverse=True)
        return fitz.Font(fontfile=str(cands[0][3])), substituted
    base = "tibi" if (bold and italic) else ("tibo" if bold else ("tiit" if italic else "tiro"))
    return fitz.Font(base), f"PDF Base14 ({base})"


def _cluster_visual_lines(page: fitz.Page) -> list[list[dict[str, Any]]]:
    raw = page.get_text("rawdict", flags=fitz.TEXTFLAGS_TEXT)
    span_counter = 0
    groups_raw: list[tuple[float, float, tuple[float, float], list[dict[str, Any]]]] = []
    for block in raw.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            dvec = tuple(float(v) for v in line.get("dir", (1.0, 0.0)))
            for span in line.get("spans", []):
                chars = span.get("chars", [])
                if not chars:
                    continue
                span_counter += 1
                oy = float(span.get("origin", (0.0, 0.0))[1])
                x0 = float(span.get("bbox", (0.0, 0.0, 0.0, 0.0))[0])
                cells = []
                for c in chars:
                    ch = c.get("c", "")
                    if not ch:
                        continue
                    cells.append(
                        {
                            "ch": ch,
                            "bbox": tuple(float(v) for v in c.get("bbox", span["bbox"])),
                            "origin_y": float(c.get("origin", (x0, oy))[1]),
                            "span_idx": span_counter,
                            "font": span.get("font", ""),
                            "size": float(span.get("size", 12.0)),
                            "flags": int(span.get("flags", 0)),
                            "color": int(span.get("color", 0)),
                            "dir": dvec,
                        }
                    )
                if cells:
                    groups_raw.append((oy, x0, dvec, cells))

    clustered: list[list[tuple[float, float, tuple[float, float], list[dict[str, Any]]]]] = []
    for entry in sorted(groups_raw, key=lambda e: (round(e[0], 1), e[1])):
        placed = False
        for grp in clustered:
            if abs(entry[0] - grp[0][0]) <= 3.0 and abs(entry[2][0] - grp[0][2][0]) < 0.05:
                grp.append(entry)
                placed = True
                break
        if not placed:
            clustered.append([entry])

    lines: list[list[dict[str, Any]]] = []
    for grp in clustered:
        grp.sort(key=lambda e: e[1])
        merged: list[dict[str, Any]] = []
        for idx, (_, _, _, cells) in enumerate(grp):
            if idx > 0 and merged and cells:
                gap = cells[0]["bbox"][0] - merged[-1]["bbox"][2]
                if gap > max(2.0, cells[0]["size"] * 0.22) and merged[-1]["ch"] != " " and cells[0]["ch"] != " ":
                    merged.append(
                        {
                            **merged[-1],
                            "ch": " ",
                            "bbox": (merged[-1]["bbox"][2], merged[-1]["bbox"][1], cells[0]["bbox"][0], merged[-1]["bbox"][3]),
                        }
                    )
            merged.extend(cells)
        if merged:
            lines.append(merged)
    return lines


def inspect_and_store_template(raw_bytes: bytes, original_filename: str, name: str, user) -> CertificateTemplate:
    """Validate, store privately, and auto-detect {{PLACEHOLDER}} tokens across PDF spans."""
    validate_pdf_upload(raw_bytes)
    tpl_id = uuid.uuid4()
    storage_name = f"{tpl_id}.pdf"
    private_storage.put_bytes(f"templates/{storage_name}", raw_bytes)

    doc = fitz.open(stream=raw_bytes, filetype="pdf")
    try:
        page_count = doc.page_count
        rect0 = doc[0].rect if page_count else fitz.Rect(0, 0, 841.89, 595.28)
        placeholders: list[dict[str, Any]] = []
        total_chars = 0
        total_images = 0

        for pno in range(page_count):
            page = doc[pno]
            pw = float(page.rect.width)
            total_images += len(page.get_images())

            # Detect horizontal underline rules
            h_rules: list[tuple[float, float, float]] = []
            try:
                for d in page.get_drawings():
                    r = d.get("rect")
                    if r and (r.x1 - r.x0) >= 18.0 and (r.y1 - r.y0) <= 3.5:
                        h_rules.append((float(r.x0), float(r.x1), float((r.y0 + r.y1) / 2.0)))
            except Exception:
                pass

            for line_cells in _cluster_visual_lines(page):
                line_text = "".join(c["ch"] for c in line_cells)
                total_chars += len(line_text.strip())
                for m in PLACEHOLDER_RE.finditer(line_text):
                    key = m.group(1).strip().upper()
                    s_i, e_i = m.span()
                    cells = line_cells[s_i:e_i]
                    if not cells:
                        continue
                    x0 = min(c["bbox"][0] for c in cells)
                    y0 = min(c["bbox"][1] for c in cells)
                    x1 = max(c["bbox"][2] for c in cells)
                    y1 = max(c["bbox"][3] for c in cells)
                    rep = next((c for c in cells if c["ch"].isalnum()), cells[0])
                    fam, bold, italic = _normalize_font(rep["font"])
                    if rep["flags"] & 16:
                        bold = True
                    if rep["flags"] & 2:
                        italic = True
                    fsize = round(rep["size"], 2)
                    base_y = rep["origin_y"]
                    color_hex = f"#{rep['color'] & 0xFFFFFF:06x}"
                    rot = round(math.degrees(math.atan2(-rep["dir"][1], rep["dir"][0])), 2)

                    # Match underline rule if present
                    rule_line = next(
                        (
                            rl
                            for rl in h_rules
                            if (base_y - 1.5) <= rl[2] <= (base_y + max(8.0, fsize * 0.45))
                            and rl[1] >= x0 - 10
                            and rl[0] <= x1 + 10
                        ),
                        None,
                    )
                    prefix = line_text[:s_i].strip()
                    suffix = line_text[e_i:].strip()

                    # Respect adjacent inline neighbors on same visual line so text never overlaps
                    left_bound = 36.0
                    right_bound = pw - 36.0
                    if prefix:
                        lcells = [c for c in line_cells[:s_i] if c["ch"].strip()]
                        if lcells:
                            left_bound = max(c["bbox"][2] for c in lcells) + 6.0
                    if suffix:
                        rcells = [c for c in line_cells[e_i:] if c["ch"].strip()]
                        if rcells:
                            right_bound = min(c["bbox"][0] for c in rcells) - 6.0

                    mid_x = (x0 + x1) / 2.0
                    centered = abs(mid_x - pw / 2.0) <= 28.0 and not prefix and not suffix
                    if rule_line and not prefix and not suffix:
                        bx0, bx1 = max(left_bound, rule_line[0]), min(right_bound, rule_line[1])
                        align = "center"
                    elif centered:
                        half = max((x1 - x0) / 2.0, min(mid_x - left_bound, right_bound - mid_x))
                        bx0, bx1 = max(24.0, mid_x - half), min(pw - 24.0, mid_x + half)
                        align = "center"
                    elif prefix and suffix:
                        bx0, bx1 = x0, max(x1, right_bound)
                        align = "left"
                    else:
                        bx0, bx1 = x0, max(x1, right_bound)
                        align = "left"

                    placeholders.append(
                        {
                            "rule_id": str(uuid.uuid4()),
                            "key": key,
                            "raw_token": m.group(0),
                            "page_number": pno,
                            "x0": round(bx0, 2),
                            "y0": round(y0, 2),
                            "x1": round(bx1, 2),
                            "y1": round(y1, 2),
                            "baseline_y": round(base_y, 2),
                            "available_width": round(max(40.0, bx1 - bx0), 2),
                            "available_height": round(max(16.0, (y1 - y0) * 1.4), 2),
                            "rotation_deg": rot,
                            "font_family": fam,
                            "font_size": fsize,
                            "min_font_size": max(6.0, round(fsize * 0.45, 1)),
                            "max_font_size": max(fsize, round(fsize * 1.35, 1)),
                            "bold": bold,
                            "italic": italic,
                            "underline": (key == "CERTIFICATE_NUMBER" and rule_line is None),
                            "multiline": False,
                            "color_hex": color_hex,
                            "align": align,
                            "vertical_align": "baseline",
                        }
                    )

        warnings: list[str] = []
        is_outlined = False
        if not placeholders:
            if total_chars < 15 and total_images > 0:
                is_outlined = True
                warnings.append(
                    "No selectable text was detected (template appears image-based or outlined). "
                    "Use OCR-assisted placement or configure placeholder coordinates manually."
                )
            else:
                warnings.append("No {{PLACEHOLDER}} tokens were found in the PDF.")

        return CertificateTemplate.objects.create(
            id=tpl_id,
            name=name,
            original_filename=original_filename,
            storage_name=storage_name,
            page_count=page_count,
            page_width_pt=float(rect0.width),
            page_height_pt=float(rect0.height),
            is_outlined_or_image=is_outlined,
            detection_warnings=warnings,
            placeholders_json=placeholders,
            uploaded_by=user,
        )
    finally:
        doc.close()


def format_cert_number(cert_type: CertificateType, serial: int) -> tuple[str, str, str]:
    """Format certificate number from CertificateType or database PortalConfiguration."""
    from apps.masterdata.lifecycle_service import get_portal_configuration

    cfg = cert_type.numbering_config_json or {}
    portal_cfg = get_portal_configuration()
    prefix = str(cfg.get("prefix") or portal_cfg.institution_code or "INST").strip()
    dept = str(cfg.get("department_code") or portal_cfg.default_department_code or "GEN").strip()
    event_code = str(cfg.get("event_code") or (cert_type.name.split()[0] if cert_type.name else "CERT")).strip()
    year = str(cfg.get("year") or date.today().year).strip()
    digits = int(cfg.get("digits", 3))
    spaced = bool(cfg.get("spaced_digits", False))

    raw_serial = str(serial).zfill(max(1, digits))
    serial_disp = "  ".join(raw_serial) if spaced else raw_serial
    pattern = cfg.get("format_pattern") or portal_cfg.default_numbering_pattern or "{prefix}/{department}/{event_code}/{year} {serial}"
    full = pattern.format(prefix=prefix, department=dept, event_code=event_code, year=year, serial=serial_disp)
    prefix_part = full[: len(full) - len(serial_disp)] if full.endswith(serial_disp) else full
    return full, prefix_part, raw_serial


def allocate_next_serial(cert_type: CertificateType) -> int:
    """Atomically reserve the next serial number for cert_type using a short row lock."""
    with transaction.atomic():
        qs = CertificateType.objects.filter(id=cert_type.id)
        if connection.features.has_select_for_update:
            qs = qs.select_for_update()
        locked_ct = qs.first() or cert_type
        cfg = dict(locked_ct.numbering_config_json or {})
        start_num = int(cfg.get("starting_number", 1))
        reserved = int(cfg.get("last_reserved_serial", 0))
        last = IssuedCertificate.objects.filter(certificate_type=locked_ct).order_by("-serial_number").first()
        highest = max(reserved, last.serial_number if last else 0)
        next_serial = highest + 1 if highest >= start_num else start_num
        cfg["last_reserved_serial"] = next_serial
        locked_ct.numbering_config_json = cfg
        locked_ct.save(update_fields=["numbering_config_json"])
        cert_type.numbering_config_json = cfg
        return next_serial


def _wrap_text_lines(font: fitz.Font, text: str, font_size: float, max_width: float) -> list[str]:
    """Wrap words cleanly within max_width without distorting glyphs."""
    paragraphs = text.splitlines() or [""]
    lines: list[str] = []
    for para in paragraphs:
        words = para.split()
        if not words:
            lines.append("")
            continue
        cur = words[0]
        for w in words[1:]:
            cand = f"{cur} {w}"
            if font.text_length(cand, fontsize=font_size) <= max_width + 0.25:
                cur = cand
            else:
                lines.append(cur)
                cur = w
        lines.append(cur)
    return lines


def _fit_field_value(
    font: fitz.Font,
    val: str,
    rule: dict[str, Any],
) -> tuple[list[str], float, float, bool, str]:
    """Fit value into rule bounds using exact font metrics.

    Returns (lines, chosen_size, max_line_width, overflows, overflow_error_msg).
    """
    avail_w = max(20.0, float(rule.get("available_width", float(rule["x1"]) - float(rule["x0"]))))
    avail_h = max(12.0, float(rule.get("available_height", max(16.0, float(rule["y1"]) - float(rule["y0"])))))
    min_sz = max(4.0, float(rule.get("min_font_size", 8.0)))
    max_sz = max(min_sz, float(rule.get("max_font_size", 36.0)))
    start_sz = min(max(float(rule.get("font_size", 24.0)), min_sz), max_sz)
    multiline = bool(rule.get("multiline", False))
    key = str(rule.get("key", "")).upper()

    if not multiline:
        single = " ".join(val.splitlines()).strip() if "\n" in val else val
        sz = start_sz
        while sz >= min_sz - 1e-6:
            w = float(font.text_length(single, fontsize=sz))
            if w <= avail_w + 0.25:
                return [single], round(sz, 2), w, False, ""
            sz -= 0.25
        sz = round(min_sz, 2)
        w = float(font.text_length(single, fontsize=sz))
        overflows = w > avail_w + 0.25
        err = (
            f"Field '{key}' overflows designated width ({w:.1f}pt > {avail_w:.1f}pt) "
            f"at minimum font size {sz:.1f}pt. Widen the field area or lower minimum size."
            if overflows
            else ""
        )
        return [single], sz, w, overflows, err

    # Explicit multiline fitting (respects both available_width and available_height)
    sz = start_sz
    while sz >= min_sz - 1e-6:
        lines = _wrap_text_lines(font, val, sz, avail_w)
        line_h = sz * 1.25
        total_h = len(lines) * line_h
        max_w = max((float(font.text_length(ln, fontsize=sz)) for ln in lines), default=0.0)
        if max_w <= avail_w + 0.25 and (total_h <= avail_h + 0.5 or len(lines) == 1):
            return lines, round(sz, 2), max_w, False, ""
        sz -= 0.25

    sz = round(min_sz, 2)
    lines = _wrap_text_lines(font, val, sz, avail_w)
    line_h = sz * 1.25
    total_h = len(lines) * line_h
    max_w = max((float(font.text_length(ln, fontsize=sz)) for ln in lines), default=0.0)
    overflows = max_w > avail_w + 0.25 or (len(lines) > 1 and total_h > avail_h + 0.5)
    err = (
        f"Multiline field '{key}' overflows bounds ({max_w:.1f}x{total_h:.1f}pt > {avail_w:.1f}x{avail_h:.1f}pt) "
        f"at minimum font size {sz:.1f}pt."
        if overflows
        else ""
    )
    return lines, sz, max_w, overflows, err


def render_template_pdf_bytes(
    template: CertificateTemplate,
    values_by_key: dict[str, str],
    numbering_config: dict[str, Any] | None = None,
    prefix_part: str = "",
    raw_serial: str = "",
    fail_on_overflow: bool = True,
    return_diagnostics: bool = False,
):
    """Shared PDF redaction + metric-fitted text insertion pipeline used by BOTH preview and final generation."""
    tpl_bytes = private_storage.get_bytes(f"templates/{template.storage_name}")
    doc = fitz.open(stream=tpl_bytes, filetype="pdf")
    chosen_sizes: dict[str, float] = {}
    overflow_errors: list[str] = []
    overlap_warnings: list[str] = []
    font_substitutions: list[dict[str, str]] = []
    num_cfg = numbering_config or {}
    static_img_before = sum(len(doc[i].get_images()) for i in range(doc.page_count))

    try:
        rules_by_page: dict[int, list[dict[str, Any]]] = {}
        for r in template.placeholders_json:
            rules_by_page.setdefault(int(r.get("page_number", 0)), []).append(r)

        for pno, rules in rules_by_page.items():
            if pno < 0 or pno >= doc.page_count:
                continue
            page = doc[pno]

            exact_tokens: list[tuple[str, fitz.Rect, float]] = []
            for lc in _cluster_visual_lines(page):
                lt = "".join(c["ch"] for c in lc)
                for m in PLACEHOLDER_RE.finditer(lt):
                    cs = lc[m.start() : m.end()]
                    if cs:
                        exact_tokens.append(
                            (
                                m.group(1).strip().upper(),
                                fitz.Rect(
                                    min(c["bbox"][0] for c in cs) - 0.15,
                                    min(c["bbox"][1] for c in cs) - 0.15,
                                    max(c["bbox"][2] for c in cs) + 0.15,
                                    max(c["bbox"][3] for c in cs) + 0.15,
                                ),
                                cs[0]["origin_y"],
                            )
                        )

            used = set()
            placeholder_rects: list[fitz.Rect] = []
            for r in rules:
                key = str(r["key"]).upper()
                best_i = None
                best_d = 1e9
                mid_x = (float(r["x0"]) + float(r["x1"])) / 2.0
                for idx, (tk, rect, by) in enumerate(exact_tokens):
                    if idx in used or tk != key:
                        continue
                    d = abs(by - float(r["baseline_y"])) * 5.0 + abs(((rect.x0 + rect.x1) / 2.0) - mid_x)
                    if d < best_d:
                        best_d = d
                        best_i = idx
                if best_i is not None:
                    used.add(best_i)
                    placeholder_rects.append(exact_tokens[best_i][1])
                    page.add_redact_annot(exact_tokens[best_i][1], fill=None)
                else:
                    rr = fitz.Rect(r["x0"], r["y0"], r["x1"], r["y1"])
                    placeholder_rects.append(rr)
                    page.add_redact_annot(rr, fill=None)

            # Capture static text words BEFORE applying edits (excluding tokens themselves)
            static_boxes: list[tuple[fitz.Rect, str]] = []
            for wx0, wy0, wx1, wy1, wtxt, *_ in page.get_text("words"):
                if "{{" in wtxt or "}}" in wtxt:
                    continue
                wr = fitz.Rect(wx0, wy0, wx1, wy1)
                if any((wr & pr).get_area() > 0.5 for pr in placeholder_rects):
                    continue
                static_boxes.append((wr, wtxt))

            if rules:
                page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE, graphics=fitz.PDF_REDACT_LINE_ART_NONE)

            for r in rules:
                key = str(r["key"]).upper()
                val = values_by_key.get(key, "")
                font, sub_font = _resolve_fitz_font(r.get("font_family", "Times New Roman"), bool(r.get("bold")), bool(r.get("italic")))
                if sub_font:
                    font_substitutions.append({"key": key, "requested": str(r.get("font_family", "")), "actual": sub_font})

                hex_col = str(r.get("color_hex", "#111827")).lstrip("#")
                rgb = (
                    (int(hex_col[0:2], 16) / 255.0, int(hex_col[2:4], 16) / 255.0, int(hex_col[4:6], 16) / 255.0)
                    if len(hex_col) == 6
                    else (0.07, 0.09, 0.15)
                )

                align = str(r.get("align", "center")).lower()
                valign = str(r.get("vertical_align", "baseline")).lower()
                raw_x0, raw_x1 = float(r["x0"]), float(r["x1"])
                avail_w = max(20.0, float(r.get("available_width", raw_x1 - raw_x0)))
                if abs(avail_w - (raw_x1 - raw_x0)) > 0.5:
                    if align == "center":
                        cx_mid = (raw_x0 + raw_x1) / 2.0
                        x0, x1 = cx_mid - avail_w / 2.0, cx_mid + avail_w / 2.0
                    elif align == "right":
                        x0, x1 = raw_x1 - avail_w, raw_x1
                    else:
                        x0, x1 = raw_x0, raw_x0 + avail_w
                else:
                    x0, x1 = raw_x0, raw_x1

                y0_box = float(r.get("y0", float(r["baseline_y"]) - float(r.get("font_size", 14.0))))
                y1_box = float(r.get("y1", float(r["baseline_y"]) + 4.0))
                base_y = float(r["baseline_y"])

                # Spaced-digit underlined certificate number with automatic fitting
                if key == "CERTIFICATE_NUMBER" and bool(num_cfg.get("spaced_digits", False)) and raw_serial:
                    min_sz = max(4.0, float(r.get("min_font_size", 8.0)))
                    max_sz = max(min_sz, float(r.get("max_font_size", 36.0)))
                    sz = min(max(float(r.get("font_size", 14.0)), min_sz), max_sz)
                    gap = 4.0
                    while sz >= min_sz - 1e-6:
                        cell_w = max(sz * 0.85, 10.0)
                        pref_w = font.text_length(prefix_part, fontsize=sz) if prefix_part else 0.0
                        dig_w = len(raw_serial) * cell_w + max(0, len(raw_serial) - 1) * gap
                        if pref_w + dig_w <= avail_w + 0.25:
                            break
                        sz -= 0.25
                    sz = round(max(sz, min_sz), 2)
                    cell_w = max(sz * 0.85, 10.0)
                    pref_w = font.text_length(prefix_part, fontsize=sz) if prefix_part else 0.0
                    dig_w = len(raw_serial) * cell_w + max(0, len(raw_serial) - 1) * gap
                    total_w = pref_w + dig_w
                    if total_w > avail_w + 0.25:
                        overflow_errors.append(
                            f"Field 'CERTIFICATE_NUMBER' overflows width ({total_w:.1f}pt > {avail_w:.1f}pt) at {sz:.1f}pt."
                        )
                    chosen_sizes[key] = sz

                    sx = (((x0 + x1) / 2.0) - total_w / 2.0) if align == "center" else (x1 - total_w if align == "right" else x0)
                    tw = fitz.TextWriter(page.rect)
                    if prefix_part:
                        tw.append(fitz.Point(sx, base_y), prefix_part, font=font, fontsize=sz)
                    cx = sx + pref_w
                    for ch in raw_serial:
                        cw = font.text_length(ch, fontsize=sz)
                        tw.append(fitz.Point(cx + (cell_w - cw) / 2.0, base_y), ch, font=font, fontsize=sz)
                        page.draw_line(fitz.Point(cx + 1.0, base_y + 2.0), fitz.Point(cx + cell_w - 1.0, base_y + 2.0), color=rgb, width=0.8)
                        cx += cell_w + gap
                    tw.write_text(page, color=rgb)
                    continue

                lines, sz, _, overflows, ov_err = _fit_field_value(font, val, r)
                chosen_sizes[key] = sz
                if overflows and ov_err:
                    overflow_errors.append(ov_err)

                if valign == "middle":
                    eff_base_y = ((y0_box + y1_box) / 2.0) + ((font.ascender + font.descender) * sz / 2.0)
                elif valign == "top":
                    eff_base_y = y0_box + (font.ascender * sz)
                else:
                    eff_base_y = base_y

                line_h = sz * 1.25
                tw = fitz.TextWriter(page.rect)
                for idx, line_str in enumerate(lines):
                    ly = eff_base_y + idx * line_h
                    w = float(font.text_length(line_str, fontsize=sz))
                    lx = (((x0 + x1) / 2.0) - w / 2.0) if align == "center" else (x1 - w if align == "right" else x0)
                    tw.append(fitz.Point(lx, ly), line_str, font=font, fontsize=sz)
                    if r.get("underline") and line_str.strip():
                        page.draw_line(fitz.Point(lx, ly + 2.0), fitz.Point(lx + w, ly + 2.0), color=rgb, width=0.8)
                    # Check rendered text box against static elements for overlap
                    if line_str.strip():
                        ins_rect = fitz.Rect(lx, ly - max(sz * font.ascender, sz * 0.75), lx + w, ly + max(-sz * font.descender, sz * 0.25))
                        for sb, stxt in static_boxes:
                            if (ins_rect & sb).get_area() > 4.0:
                                overlap_warnings.append(f"Field '{key}' overlaps template text '{stxt}'.")
                                break
                tw.write_text(page, color=rgb)

        if fail_on_overflow and overflow_errors:
            raise ValueError("; ".join(overflow_errors))

        static_img_after = sum(len(doc[i].get_images()) for i in range(doc.page_count))
        pdf_bytes = doc.tobytes(garbage=3, deflate=True)
        if return_diagnostics:
            return pdf_bytes, chosen_sizes, overflow_errors, {
                "overlap_warnings": overlap_warnings,
                "font_substitutions": font_substitutions,
                "fixed_elements_preserved": (static_img_after == static_img_before),
            }
        return pdf_bytes, chosen_sizes, overflow_errors
    finally:
        doc.close()


def render_template_preview_png(
    template: CertificateTemplate,
    values_by_key: dict[str, str],
    numbering_config: dict[str, Any] | None = None,
    prefix_part: str = "",
    raw_serial: str = "",
    dpi: int = 130,
) -> dict[str, Any]:
    """Render both original template and fitted output PNG through the exact same PDF replacement engine."""
    orig_doc = fitz.open(stream=private_storage.get_bytes(f"templates/{template.storage_name}"), filetype="pdf")
    try:
        orig_b64_png = base64.b64encode(orig_doc[0].get_pixmap(dpi=dpi, alpha=False).tobytes("png")).decode("ascii")
    finally:
        orig_doc.close()

    pdf_bytes, chosen_sizes, overflow_errors, diag = render_template_pdf_bytes(
        template=template,
        values_by_key=values_by_key,
        numbering_config=numbering_config,
        prefix_part=prefix_part,
        raw_serial=raw_serial,
        fail_on_overflow=False,
        return_diagnostics=True,
    )
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        pix = doc[0].get_pixmap(dpi=dpi, alpha=False)
        b64_png = base64.b64encode(pix.tobytes("png")).decode("ascii")
    finally:
        doc.close()
    return {
        "original_png_base64": orig_b64_png,
        "preview_png_base64": b64_png,
        "chosen_font_sizes": chosen_sizes,
        "overflow_errors": overflow_errors,
        "overlap_warnings": diag["overlap_warnings"],
        "font_substitutions": diag["font_substitutions"],
        "fixed_elements_preserved": diag["fixed_elements_preserved"],
        "can_generate": len(overflow_errors) == 0,
    }


def _resolve_placeholder_value(
    key: str,
    cert_req: CertificateRequest,
    master_rec: StudentMasterRecord | None,
    cert_number_full: str,
) -> str:
    """Resolve any standard or admin-defined custom placeholder dynamically from DB & master record."""
    ukey = key.upper()
    if ukey == "CERTIFICATE_NUMBER":
        return cert_number_full
    if ukey == "EVENT_NAME":
        return cert_req.certificate_type.event.name if cert_req.certificate_type.event else cert_req.certificate_type.name
    if ukey == "EVENT_DATE":
        if cert_req.certificate_type.event and cert_req.certificate_type.event.start_date:
            return cert_req.certificate_type.event.start_date.isoformat()
        return cert_req.submitted_at.date().isoformat()
    if ukey == "FACULTY_NAME":
        if cert_req.reviewed_by:
            return cert_req.reviewed_by.full_name or cert_req.reviewed_by.username
        return ""

    field_obj = CertificateField.objects.filter(key=ukey, is_enabled=True).first()
    if field_obj and field_obj.is_column_missing and field_obj.missing_behavior == MissingValueBehavior.ERROR:
        raise ValueError(f"Source Excel column '{field_obj.source_column}' for field '{ukey}' is missing.")

    val = ""
    if master_rec:
        if field_obj:
            val = str(master_rec.values_by_field_id.get(str(field_obj.id), "")).strip()
        if not val and ukey == "STUDENT_NAME":
            val = master_rec.full_name
        elif not val and ukey == "REGISTER_NUMBER":
            val = master_rec.registration_number
        elif not val and ukey == "DEPARTMENT":
            val = master_rec.department
        elif not val and ukey == "STUDENT_EMAIL":
            val = master_rec.email
        elif not val and ukey == "BATCH":
            val = master_rec.batch_label
        elif not val and ukey == "GRADUATION_YEAR":
            val = str(master_rec.graduation_year) if master_rec.graduation_year else ""
        elif not val and field_obj and field_obj.source_column:
            val = str(master_rec.raw_columns.get(field_obj.source_column, "")).strip()

    if not val and ukey not in RESERVED_STUDENT_PLACEHOLDER_KEYS:
        val = _resolve_question_answer_placeholder(ukey, cert_req)

    if not val and field_obj:
        if field_obj.missing_behavior == MissingValueBehavior.DEFAULT and field_obj.default_value:
            return field_obj.default_value
        if field_obj.missing_behavior == MissingValueBehavior.ERROR and field_obj.is_mandatory:
            raise ValueError(f"Missing required value for '{ukey}' on master record {cert_req.student.registration_number}.")
    return val


def _resolve_question_answer_placeholder(ukey: str, cert_req: CertificateRequest) -> str:
    """Resolve custom non-reserved template placeholders from approved student question answers."""
    if not ukey or ukey in RESERVED_STUDENT_PLACEHOLDER_KEYS:
        return ""
    answers_list = [a for a in (cert_req.answers_json or []) if isinstance(a, dict)]
    if not answers_list:
        return ""
    by_qid = {str(a.get("question_id", "")): a for a in answers_list if a.get("question_id")}
    by_order = {
        int(a["order"]): a
        for a in answers_list
        if a.get("order") is not None and str(a.get("order")).isdigit()
    }
    qs = list(
        QuestionDefinition.objects.filter(
            certificate_type=cert_req.certificate_type,
            template_placeholder_key__iexact=ukey,
        ).order_by("-version", "order")
    )
    exact_qs = [q for q in qs if q.version == cert_req.question_version and q.is_active]
    other_qs = [q for q in qs if q not in exact_qs]
    for q in [*exact_qs, *other_qs]:
        ans_entry = by_qid.get(str(q.id))
        if ans_entry is None and q.version == cert_req.question_version:
            ans_entry = by_order.get(q.order)
        if ans_entry is None:
            continue
        raw = ans_entry.get("answer")
        if raw is None:
            raw = ans_entry.get("value")
        if raw is None:
            continue
        text_val = str(raw).strip()
        if text_val != "":
            return text_val
    return ""


def _cleanup_superseded_issued_file(storage_name: str, actor_id=None) -> None:
    if not storage_name:
        return
    rel_key = f"issued/{storage_name}"
    try:
        private_storage.delete_bytes(rel_key)
    except Exception:
        from apps.certificates.models import BackgroundJob, JobStatus

        BackgroundJob.objects.create(
            job_type="STORAGE_DELETE",
            status=JobStatus.QUEUED,
            total_items=1,
            max_attempts=5,
            payload_json={"relative_path": rel_key, "source": "IssuedCertificateReissue"},
            created_by_id=actor_id,
        )


def generate_certificate_for_request(cert_req: CertificateRequest, issuer, reissue: bool = False) -> IssuedCertificate:
    """Generate a genuine, self-contained, verified PDF certificate without holding DB locks during rendering."""
    if not reissue:
        existing = IssuedCertificate.objects.filter(request=cert_req).first()
        if existing:
            if existing.is_revoked:
                raise ValueError("Existing certificate is revoked; reissue explicitly.")
            return existing

    cert_type = cert_req.certificate_type
    template = cert_type.template
    if not template:
        raise ValueError(f"No PDF template assigned to certificate type '{cert_type.name}'.")

    master_rec = StudentMasterRecord.objects.filter(
        registration_number__iexact=cert_req.student.registration_number,
        is_archived=False,
    ).first()
    if not master_rec:
        raise ValueError(
            f"Active Master Data record not found for '{cert_req.student.registration_number}'. Cannot generate certificate without authoritative master data."
        )
    serial = allocate_next_serial(cert_type)
    cert_num_full, prefix_part, raw_serial = format_cert_number(cert_type, serial)

    values_by_key: dict[str, str] = {}
    for r in template.placeholders_json:
        k = str(r["key"]).upper()
        values_by_key[k] = _resolve_placeholder_value(k, cert_req, master_rec, cert_num_full)

    # Render and verify PDF outside any database transaction/lock
    pdf_bytes, chosen_sizes, _ = render_template_pdf_bytes(
        template=template,
        values_by_key=values_by_key,
        numbering_config=cert_type.numbering_config_json,
        prefix_part=prefix_part,
        raw_serial=raw_serial,
        fail_on_overflow=True,
    )

    with pikepdf.Pdf.open(io.BytesIO(pdf_bytes)) as pk:
        if len(pk.pages) != template.page_count:
            raise RuntimeError("Generated PDF page count mismatch.")
    chk_doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        for pno in range(chk_doc.page_count):
            if PLACEHOLDER_RE.search(chk_doc[pno].get_text("text")):
                raise RuntimeError("Unreplaced placeholder detected in generated PDF.")
    finally:
        chk_doc.close()

    # Encrypt finished PDF at rest outside web root
    cert_id = uuid.uuid4()
    storage_name = f"{cert_id}.pdf.enc"
    enc_blob = encrypt_envelope(pdf_bytes, aad=f"issued:{cert_id}".encode("utf-8"))
    private_storage.put_bytes(f"issued/{storage_name}", enc_blob)

    # Short atomic commit to record IssuedCertificate and update request status
    with transaction.atomic():
        req_qs = CertificateRequest.objects.filter(id=cert_req.id)
        if connection.features.has_select_for_update:
            req_qs = req_qs.select_for_update()
        locked_req = req_qs.first() or cert_req

        existing = IssuedCertificate.objects.filter(request=locked_req).first()
        if existing:
            if not reissue:
                if existing.is_revoked:
                    raise ValueError("Existing certificate is revoked; reissue explicitly.")
                return existing
            old_storage_name = existing.storage_name
            existing.delete()
            if old_storage_name and old_storage_name != storage_name:
                issuer_id = getattr(issuer, "id", None)
                transaction.on_commit(lambda name=old_storage_name, aid=issuer_id: _cleanup_superseded_issued_file(name, aid))

        issued = IssuedCertificate.objects.create(
            id=cert_id,
            request=locked_req,
            student=locked_req.student,
            certificate_type=cert_type,
            certificate_number=cert_num_full,
            serial_number=serial,
            storage_name=storage_name,
            chosen_font_sizes_json=chosen_sizes,
            verification_passed=True,
            issued_by=issuer,
        )
        locked_req.status = "ISSUED"
        locked_req.version = (locked_req.version or 1) + 1
        locked_req.save(update_fields=["status", "version", "updated_at"])
        cert_req.status = "ISSUED"
        cert_req.version = locked_req.version
        cert_req.issued_certificate = issued
    return issued


def load_decrypted_certificate_pdf(issued: IssuedCertificate) -> bytes:
    blob = private_storage.get_bytes(f"issued/{issued.storage_name}")
    return decrypt_envelope(blob, expected_aad=f"issued:{issued.id}".encode("utf-8"))
