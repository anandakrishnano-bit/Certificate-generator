"""Native PDF template inspection, data-driven placeholder resolution, redaction, fitting, and generation."""

from __future__ import annotations

import math
import os
import re
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any

import pikepdf
import pymupdf as fitz
from django.conf import settings
from fontTools.ttLib import TTFont

from apps.accounts.crypto_utils import decrypt_envelope, encrypt_envelope
from apps.accounts.storage_backend import private_storage
from apps.certificates.models import CertificateRequest, CertificateTemplate, CertificateType, IssuedCertificate
from apps.masterdata.models import CertificateField, MissingValueBehavior, StudentMasterRecord

PLACEHOLDER_RE = re.compile(r"\{\{\s*([A-Za-z0-9_]+)\s*\}\}")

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
                entries.append((fam, any(k in sl for k in ("bold", "black", "semibold")), any(k in sl for k in ("italic", "oblique")), p))
            except Exception:
                continue
    return entries


def _resolve_fitz_font(family: str, bold: bool, italic: bool) -> fitz.Font:
    req = (family or "Times New Roman").strip().lower()
    req = _FONT_ALIASES.get(req.replace(" ", ""), req)
    idx = _system_font_index()
    cands = [e for e in idx if e[0].lower() == req]
    if not cands:
        for fb in ("arial", "segoe ui", "times new roman", "dejavu sans", "liberation sans"):
            cands = [e for e in idx if e[0].lower() == fb]
            if cands:
                break
    if cands:
        cands.sort(key=lambda e: int(e[1] == bold) + int(e[2] == italic), reverse=True)
        return fitz.Font(fontfile=str(cands[0][3]))
    base = "tibi" if (bold and italic) else ("tibo" if bold else ("tiit" if italic else "tiro"))
    return fitz.Font(base)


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
                    merged.append({**merged[-1], "ch": " ", "bbox": (merged[-1]["bbox"][2], merged[-1]["bbox"][1], cells[0]["bbox"][0], merged[-1]["bbox"][3])})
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
                    mid_x = (x0 + x1) / 2.0
                    centered = abs(mid_x - pw / 2.0) <= 28.0 and not prefix and not suffix
                    if rule_line and not prefix and not suffix:
                        bx0, bx1 = rule_line[0], rule_line[1]
                        align = "center"
                    elif centered:
                        half = max((x1 - x0) / 2.0, min(mid_x - 36.0, pw - 36.0 - mid_x), 140.0)
                        bx0, bx1 = max(24.0, mid_x - half), min(pw - 24.0, mid_x + half)
                        align = "center"
                    else:
                        bx0, bx1 = x0, max(x1, pw - 48.0)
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
                            "rotation_deg": rot,
                            "font_family": fam,
                            "font_size": fsize,
                            "min_font_size": max(8.0, round(fsize * 0.45, 1)),
                            "max_font_size": max(fsize, round(fsize * 1.35, 1)),
                            "bold": bold,
                            "italic": italic,
                            "underline": (key == "CERTIFICATE_NUMBER" and rule_line is None),
                            "color_hex": color_hex,
                            "align": align,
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
    """Format certificate number like 'KARE/CSE/Smartlink/2026 0  1  007' or configurable pattern."""
    cfg = cert_type.numbering_config_json or {}
    prefix = cfg.get("prefix", "KARE")
    dept = cfg.get("department_code", "CSE")
    event_code = cfg.get("event_code", cert_type.name.split()[0] if cert_type.name else "CERT")
    year = str(cfg.get("year", "2026"))
    digits = int(cfg.get("digits", 3))
    spaced = bool(cfg.get("spaced_digits", False))

    raw_serial = str(serial).zfill(max(1, digits))
    serial_disp = "  ".join(raw_serial) if spaced else raw_serial
    pattern = cfg.get("format_pattern", "{prefix}/{department}/{event_code}/{year} {serial}")
    full = pattern.format(prefix=prefix, department=dept, event_code=event_code, year=year, serial=serial_disp)
    prefix_part = full[: len(full) - len(serial_disp)] if full.endswith(serial_disp) else full
    return full, prefix_part, raw_serial


def allocate_next_serial(cert_type: CertificateType) -> int:
    cfg = cert_type.numbering_config_json or {}
    start_num = int(cfg.get("starting_number", 1))
    last = IssuedCertificate.objects.filter(certificate_type=cert_type).order_by("-serial_number").first()
    if last and last.serial_number >= start_num:
        return last.serial_number + 1
    return start_num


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
        elif not val and field_obj and field_obj.source_column:
            val = str(master_rec.raw_columns.get(field_obj.source_column, "")).strip()

    if not val:
        if ukey == "STUDENT_NAME":
            val = cert_req.student.full_name or cert_req.student.username
        elif ukey == "REGISTER_NUMBER":
            val = cert_req.student.registration_number
        elif ukey == "DEPARTMENT":
            val = cert_req.student.department

    if not val and field_obj:
        if field_obj.missing_behavior == MissingValueBehavior.DEFAULT and field_obj.default_value:
            return field_obj.default_value
        if field_obj.missing_behavior == MissingValueBehavior.ERROR and field_obj.is_mandatory:
            raise ValueError(f"Missing required value for '{ukey}' on student {cert_req.student.registration_number}.")
    return val


def generate_certificate_for_request(cert_req: CertificateRequest, issuer) -> IssuedCertificate:
    """Generate a genuine, self-contained, verified PDF certificate and store it encrypted at rest."""
    existing = IssuedCertificate.objects.filter(request=cert_req).first()
    if existing:
        return existing

    cert_type = cert_req.certificate_type
    template = cert_type.template
    if not template:
        raise ValueError(f"No PDF template assigned to certificate type '{cert_type.name}'.")

    tpl_bytes = private_storage.get_bytes(f"templates/{template.storage_name}")

    master_rec = StudentMasterRecord.objects.filter(registration_number__iexact=cert_req.student.registration_number).first()
    serial = allocate_next_serial(cert_type)
    cert_num_full, prefix_part, raw_serial = format_cert_number(cert_type, serial)

    doc = fitz.open(stream=tpl_bytes, filetype="pdf")
    chosen_sizes: dict[str, float] = {}
    try:
        rules_by_page: dict[int, list[dict[str, Any]]] = {}
        for r in template.placeholders_json:
            rules_by_page.setdefault(int(r.get("page_number", 0)), []).append(r)

        for pno, rules in rules_by_page.items():
            if pno < 0 or pno >= doc.page_count:
                continue
            page = doc[pno]

            # Exact token rects for surgical redaction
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
                                    min(c["bbox"][0] for c in cs) - 0.5,
                                    min(c["bbox"][1] for c in cs) - 0.5,
                                    max(c["bbox"][2] for c in cs) + 0.5,
                                    max(c["bbox"][3] for c in cs) + 0.5,
                                ),
                                cs[0]["origin_y"],
                            )
                        )

            used = set()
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
                    page.add_redact_annot(exact_tokens[best_i][1], fill=None)
                else:
                    page.add_redact_annot(fitz.Rect(r["x0"], r["y0"], r["x1"], r["y1"]), fill=None)

            if rules:
                page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE, graphics=fitz.PDF_REDACT_LINE_ART_NONE)

            # Insert fitted text
            num_cfg = cert_type.numbering_config_json or {}
            for r in rules:
                key = str(r["key"]).upper()
                val = _resolve_placeholder_value(key, cert_req, master_rec, cert_num_full)
                font = _resolve_fitz_font(r.get("font_family", "Times New Roman"), bool(r.get("bold")), bool(r.get("italic")))

                avail_w = max(20.0, float(r.get("available_width", float(r["x1"]) - float(r["x0"]))))
                min_sz = max(6.0, float(r.get("min_font_size", 10.0)))
                max_sz = max(min_sz, float(r.get("max_font_size", 36.0)))
                sz = min(max(float(r.get("font_size", 24.0)), min_sz), max_sz)

                while sz >= min_sz + 0.24:
                    if font.text_length(val, fontsize=sz) <= avail_w + 0.25:
                        break
                    sz -= 0.25
                sz = round(max(sz, min_sz), 2)
                chosen_sizes[key] = sz

                hex_col = str(r.get("color_hex", "#111827")).lstrip("#")
                rgb = (
                    (int(hex_col[0:2], 16) / 255.0, int(hex_col[2:4], 16) / 255.0, int(hex_col[4:6], 16) / 255.0)
                    if len(hex_col) == 6
                    else (0.07, 0.09, 0.15)
                )

                base_y = float(r["baseline_y"])
                align = str(r.get("align", "center")).lower()
                x0, x1 = float(r["x0"]), float(r["x1"])

                if key == "CERTIFICATE_NUMBER" and bool(num_cfg.get("spaced_digits", False)):
                    cell_w = max(sz * 0.85, 11.0)
                    gap = 4.0
                    pref_w = font.text_length(prefix_part, fontsize=sz) if prefix_part else 0.0
                    dig_w = len(raw_serial) * cell_w + max(0, len(raw_serial) - 1) * gap
                    total_w = pref_w + dig_w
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

                w = font.text_length(val, fontsize=sz)
                lx = (((x0 + x1) / 2.0) - w / 2.0) if align == "center" else (x1 - w if align == "right" else x0)
                tw = fitz.TextWriter(page.rect)
                tw.append(fitz.Point(lx, base_y), val, font=font, fontsize=sz)
                tw.write_text(page, color=rgb)
                if r.get("underline") and val.strip():
                    page.draw_line(fitz.Point(lx, base_y + 2.0), fitz.Point(lx + w, base_y + 2.0), color=rgb, width=0.8)

        pdf_bytes = doc.tobytes(garbage=3, deflate=True)
    finally:
        doc.close()

    # Validate with pikepdf & PyMuPDF (zero remaining placeholders)
    import io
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

    issued = IssuedCertificate.objects.create(
        id=cert_id,
        request=cert_req,
        student=cert_req.student,
        certificate_type=cert_type,
        certificate_number=cert_num_full,
        serial_number=serial,
        storage_name=storage_name,
        chosen_font_sizes_json=chosen_sizes,
        verification_passed=True,
        issued_by=issuer,
    )
    cert_req.status = "ISSUED"
    cert_req.save(update_fields=["status", "updated_at"])
    return issued


def load_decrypted_certificate_pdf(issued: IssuedCertificate) -> bytes:
    blob = private_storage.get_bytes(f"issued/{issued.storage_name}")
    return decrypt_envelope(blob, expected_aad=f"issued:{issued.id}".encode("utf-8"))
