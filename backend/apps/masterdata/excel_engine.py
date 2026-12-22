"""Secure in-memory Excel processing, AES-256-GCM storage, and dynamic custom-field discovery."""

from __future__ import annotations

import hashlib
import io
import re
import uuid
import zipfile
from pathlib import Path
from typing import Any

import msoffcrypto
import openpyxl
from django.conf import settings
from django.db import transaction

from apps.accounts.crypto_utils import decrypt_envelope, encrypt_envelope
from apps.accounts.models import User, UserRole
from apps.accounts.storage_backend import private_storage
from apps.masterdata.models import (
    CertificateField,
    FieldCategory,
    FieldConfigHistory,
    FieldDataType,
    MasterWorkbook,
    StudentMasterRecord,
)

DEFAULT_CATEGORIES = [
    ("Student Information", "student-information", 10, True),
    ("Academic Information", "academic-information", 20, True),
    ("Event Information", "event-information", 30, True),
    ("Certificate Information", "certificate-information", 40, True),
    ("Payment Information", "payment-information", 50, True),
    ("Department Information", "department-information", 60, True),
    ("Custom Fields", "custom-fields", 90, True),
]

STANDARD_FIELDS_SEED = [
    ("STUDENT_NAME", "Student Name", "student-information", FieldDataType.TEXT, True, False, True, True),
    ("REGISTER_NUMBER", "Register Number", "student-information", FieldDataType.REGISTER_NUMBER, True, False, True, True),
    ("DEPARTMENT", "Department", "department-information", FieldDataType.TEXT, False, False, True, True),
    ("STUDENT_EMAIL", "Email", "student-information", FieldDataType.EMAIL, False, False, True, True),
    ("CERTIFICATE_NUMBER", "Certificate Number", "certificate-information", FieldDataType.GENERATED_ID, True, True, True, True),
    ("EVENT_NAME", "Event Name", "event-information", FieldDataType.TEXT, False, True, True, True),
    ("EVENT_DATE", "Event Date", "event-information", FieldDataType.DATE, False, True, True, True),
    ("COURSE_NAME", "Course Name", "academic-information", FieldDataType.TEXT, False, False, True, True),
    ("FACULTY_NAME", "Faculty Name", "academic-information", FieldDataType.TEXT, False, True, True, True),
    ("BATCH", "Academic Batch", "academic-information", FieldDataType.TEXT, False, False, True, True),
    ("GRADUATION_YEAR", "Graduation Year", "academic-information", FieldDataType.NUMBER, False, False, True, True),
]

_KNOWN_HEADER_TO_KEY = {
    "student name": "STUDENT_NAME",
    "name": "STUDENT_NAME",
    "full name": "STUDENT_NAME",
    "name of the student": "STUDENT_NAME",
    "register number": "REGISTER_NUMBER",
    "reg no": "REGISTER_NUMBER",
    "reg_no": "REGISTER_NUMBER",
    "registration number": "REGISTER_NUMBER",
    "department": "DEPARTMENT",
    "dept": "DEPARTMENT",
    "branch": "DEPARTMENT",
    "email": "STUDENT_EMAIL",
    "student email": "STUDENT_EMAIL",
    "course name": "COURSE_NAME",
    "course": "COURSE_NAME",
    "batch": "BATCH",
    "batch label": "BATCH",
    "academic batch": "BATCH",
    "cohort": "BATCH",
    "graduation year": "GRADUATION_YEAR",
    "grad year": "GRADUATION_YEAR",
    "passing year": "GRADUATION_YEAR",
    "passout year": "GRADUATION_YEAR",
    "year of passing": "GRADUATION_YEAR",
}


def ensure_default_categories() -> dict[str, FieldCategory]:
    """Idempotently ensure standard field categories exist without seeding empty CertificateFields."""
    cat_map: dict[str, FieldCategory] = {}
    for name, slug, order, is_sys in DEFAULT_CATEGORIES:
        cat, _ = FieldCategory.objects.get_or_create(
            slug=slug,
            defaults={"name": name, "display_order": order, "is_system": is_sys},
        )
        cat_map[slug] = cat
    return cat_map


def ensure_default_categories_and_fields() -> None:
    """Explicit opt-in seeder for standard categories and base fields (never called automatically on startup/GET)."""
    cat_map = ensure_default_categories()
    for key, label, cat_slug, dtype, mandatory, auto_gen, vis_stu, vis_fac in STANDARD_FIELDS_SEED:
        CertificateField.objects.get_or_create(
            key=key,
            defaults={
                "label": label,
                "category": cat_map[cat_slug],
                "data_type": dtype,
                "is_mandatory": mandatory,
                "is_auto_generated": auto_gen,
                "is_system_standard": True,
                "visible_to_student": vis_stu,
                "visible_to_faculty": vis_fac,
                "usable_in_certificate": True,
                "exportable": True,
            },
        )


def validate_excel_bytes(raw_bytes: bytes, filename: str) -> None:
    """Validate Excel upload strictly by file signature and size (never trust browser MIME)."""
    max_bytes = getattr(settings, "MAX_EXCEL_UPLOAD_BYTES", 15 * 1024 * 1024)
    if len(raw_bytes) > max_bytes:
        raise ValueError(f"Excel file exceeds maximum allowed size ({max_bytes // (1024 * 1024)} MB).")
    ext = Path(filename).suffix.lower()
    if ext not in (".xlsx", ".xlsm"):
        raise ValueError("Only .xlsx and .xlsm Excel workbooks are permitted.")
    # ZIP-based OOXML (PK\x03\x04) or encrypted OLE compound (D0 CF 11 E0)
    if not (raw_bytes.startswith(b"PK\x03\x04") or raw_bytes.startswith(b"\xd0\xcf\x11\xe0")):
        raise ValueError("Invalid Excel file signature.")
    if raw_bytes.startswith(b"PK\x03\x04"):
        max_uncompressed = getattr(settings, "MAX_EXCEL_UNCOMPRESSED_BYTES", 100 * 1024 * 1024)
        try:
            with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
                infos = zf.infolist()
                if len(infos) > 500:
                    raise ValueError("Excel archive contains too many internal entries.")
                total_uncompressed = sum(max(0, info.file_size) for info in infos)
                if total_uncompressed > max_uncompressed:
                    raise ValueError("Excel archive exceeds maximum safe expanded size limit.")
        except zipfile.BadZipFile as exc:
            raise ValueError("Invalid or corrupted Excel archive.") from exc


def _open_workbook_in_memory(raw_bytes: bytes, password: str | None = None) -> openpyxl.Workbook:
    """Open Excel bytes strictly in memory with read_only=True, data_only=True (macros never executed)."""
    bio = io.BytesIO(raw_bytes)
    office = msoffcrypto.OfficeFile(bio)
    if office.is_encrypted():
        if not password:
            raise ValueError("Workbook is password-encrypted. Provide workbook_password.")
        dec = io.BytesIO()
        office.load_key(password=password)
        office.decrypt(dec)
        dec.seek(0)
        return openpyxl.load_workbook(dec, read_only=True, data_only=True)
    bio.seek(0)
    return openpyxl.load_workbook(bio, read_only=True, data_only=True)


def _cell_to_str(val: Any) -> str:
    """Convert Excel cell value to string while preserving leading zeroes on text identifiers."""
    if val is None:
        return ""
    if isinstance(val, bool):
        return "Yes" if val else "No"
    if isinstance(val, float) and val.is_integer():
        return str(int(val))
    return str(val).strip()


def _infer_data_type(header: str, sample_values: list[str]) -> str:
    hl = header.lower()
    if "email" in hl or "mail" in hl:
        return FieldDataType.EMAIL
    if "date" in hl or "dob" in hl:
        return FieldDataType.DATE
    if "fee" in hl or "amount" in hl or "payment" in hl and "status" not in hl:
        return FieldDataType.CURRENCY
    if "hours" in hl or "count" in hl or "marks" in hl or "score" in hl:
        return FieldDataType.NUMBER
    if "register" in hl or "roll" in hl or "usn" in hl:
        return FieldDataType.REGISTER_NUMBER
    non_empty = [v for v in sample_values if v]
    if non_empty:
        if all(v.lower() in ("yes", "no", "true", "false") for v in non_empty):
            return FieldDataType.BOOLEAN
        if all(re.fullmatch(r"-?\d+", v) and not (len(v) > 1 and v.startswith("0")) for v in non_empty):
            return FieldDataType.NUMBER
        if all(re.fullmatch(r"-?\d+\.\d+", v) for v in non_empty):
            return FieldDataType.DECIMAL
    return FieldDataType.TEXT


def _normalize_field_key(header: str) -> str:
    key = re.sub(r"[^A-Za-z0-9]+", "_", header.strip()).strip("_").upper()
    return key[:76] or "CUSTOM_FIELD"


def _disambiguate_headers(hdr_row) -> tuple[list[str], list[str]]:
    """Normalize sheet headers and deterministically disambiguate duplicate Excel column names."""
    raw_headers = [_cell_to_str(c) or f"Column_{i + 1}" for i, c in enumerate(hdr_row)]
    while (
        raw_headers
        and raw_headers[-1].startswith("Column_")
        and len(hdr_row) >= len(raw_headers)
        and hdr_row[len(raw_headers) - 1] is None
    ):
        raw_headers.pop()

    seen_counts: dict[str, int] = {}
    unique_headers: list[str] = []
    dups: list[str] = []
    for h in raw_headers:
        norm = h.casefold()
        cnt = seen_counts.get(norm, 0) + 1
        seen_counts[norm] = cnt
        if cnt > 1:
            dups.append(h)
            unique_headers.append(f"{h} (Col {cnt})")
        else:
            unique_headers.append(h)
    return unique_headers, list(dict.fromkeys(dups))


def store_encrypted_workbook(raw_bytes: bytes, original_filename: str, user) -> MasterWorkbook:
    """Encrypt raw Excel bytes with AES-256-GCM envelope encryption and store in private storage."""
    validate_excel_bytes(raw_bytes, original_filename)

    wb_id = uuid.uuid4()
    enc_name = f"{wb_id}.cdwb.enc"
    aad = f"workbook:{wb_id}".encode("utf-8")
    encrypted_blob = encrypt_envelope(raw_bytes, aad=aad)
    private_storage.put_bytes(f"workbooks/{enc_name}", encrypted_blob)

    sha256 = hashlib.sha256(raw_bytes).hexdigest()
    wb = _open_workbook_in_memory(raw_bytes)
    dup_cols: list[str] = []
    try:
        sheets = list(wb.sheetnames)
        first_sheet = sheets[0] if sheets else ""
        headers: list[str] = []
        if first_sheet:
            ws = wb[first_sheet]
            hdr_row = next(ws.iter_rows(values_only=True), None)
            if hdr_row:
                headers, dup_cols = _disambiguate_headers(hdr_row)
    finally:
        wb.close()

    return MasterWorkbook.objects.create(
        id=wb_id,
        original_filename=original_filename,
        encrypted_storage_name=enc_name,
        sha256_plaintext=sha256,
        sheet_names=sheets,
        selected_sheet=first_sheet,
        detected_headers=headers,
        duplicate_headers=dup_cols,
        uploaded_by=user,
    )


def load_decrypted_workbook_bytes(mw: MasterWorkbook) -> bytes:
    """Decrypt an AES-256-GCM protected master workbook strictly in memory."""
    blob = private_storage.get_bytes(f"workbooks/{mw.encrypted_storage_name}")
    return decrypt_envelope(blob, expected_aad=f"workbook:{mw.id}".encode("utf-8"))


_SENSITIVE_DISCOVERY_KEYWORDS = (
    "SECRET",
    "INTERNAL",
    "CONFIDENTIAL",
    "REMARK",
    "NOTE",
    "AADHAAR",
    "AADHAR",
    "PAN_",
    "PAN ",
    "PASSPORT",
    "SALARY",
    "INCOME",
    "MEDICAL",
    "DISCIPLIN",
    "PASSWORD",
    "PASSCODE",
    "TOKEN",
)


def _is_sensitive_custom_column(header: str, key: str) -> bool:
    hay = f" {header.upper()} {key.upper()} "
    return any(kw in hay for kw in _SENSITIVE_DISCOVERY_KEYWORDS)


def import_and_discover_fields(
    mw: MasterWorkbook,
    sheet_name: str,
    column_overrides: dict[str, str] | None = None,
    actor=None,
    workbook_password: str | None = None,
) -> dict[str, Any]:
    """Read an encrypted master workbook in RAM, discover new columns, flag missing ones, and sync student rows."""
    cat_map = ensure_default_categories()
    custom_cat = cat_map["custom-fields"]

    raw_bytes = load_decrypted_workbook_bytes(mw)
    wb = _open_workbook_in_memory(raw_bytes, password=workbook_password)
    try:
        if sheet_name not in wb.sheetnames:
            raise ValueError(f"Worksheet '{sheet_name}' not found.")
        ws = wb[sheet_name]
        rows_iter = ws.iter_rows(values_only=True)
        hdr_row = next(rows_iter, None)
        if not hdr_row:
            raise ValueError(f"Worksheet '{sheet_name}' is empty.")

        headers, dup_cols = _disambiguate_headers(hdr_row)

        raw_rows: list[tuple[int, dict[str, str]]] = []
        for r_idx, r in enumerate(rows_iter, start=2):
            if not r or not any(c is not None and str(c).strip() != "" for c in r):
                continue
            row_dict = {headers[i]: _cell_to_str(r[i] if i < len(r) else None) for i in range(len(headers))}
            raw_rows.append((r_idx, row_dict))
    finally:
        wb.close()

    # 1. Discover fields & detect missing/removed columns atomically with record synchronization
    newly_discovered: list[str] = []
    missing_columns_flagged: list[str] = []
    header_set = set(headers)

    with transaction.atomic():
        for existing_field in CertificateField.objects.filter(is_auto_generated=False).exclude(source_column=""):
            if existing_field.source_column not in header_set:
                existing_field.is_column_missing = True
                existing_field.save(update_fields=["is_column_missing", "updated_at"])
                missing_columns_flagged.append(f"{existing_field.key} (missing column '{existing_field.source_column}')")
                FieldConfigHistory.objects.create(
                    field=existing_field,
                    changed_by=actor,
                    change_summary=f"Source column '{existing_field.source_column}' missing in '{mw.original_filename}'",
                    snapshot={"source_column": existing_field.source_column, "is_column_missing": True},
                )

        column_to_field: dict[str, CertificateField] = {}
        for col in headers:
            col_l = col.lower().strip()
            target_key = (column_overrides or {}).get(col) or _KNOWN_HEADER_TO_KEY.get(col_l) or _normalize_field_key(col)
            samples = [rd[col] for _, rd in raw_rows[:20]]

            field_obj = CertificateField.objects.filter(key=target_key).first()
            if field_obj is None:
                field_obj = CertificateField.objects.filter(source_column=col).first()

            if field_obj is None:
                dtype = _infer_data_type(col, samples)
                is_sensitive = _is_sensitive_custom_column(col, target_key)
                field_obj = CertificateField.objects.create(
                    key=target_key,
                    label=col.replace("_", " ").strip(),
                    category=custom_cat,
                    data_type=dtype,
                    source_workbook=mw,
                    source_sheet=sheet_name,
                    source_column=col,
                    is_system_standard=False,
                    visible_to_student=not is_sensitive,
                    visible_to_faculty=not is_sensitive,
                    usable_in_certificate=True,
                    exportable=not is_sensitive,
                )
                newly_discovered.append(field_obj.key)
                FieldConfigHistory.objects.create(
                    field=field_obj,
                    changed_by=actor,
                    change_summary=f"Auto-discovered from '{mw.original_filename}' ({sheet_name})",
                    snapshot={"source_column": col, "data_type": dtype},
                )
            else:
                changed = False
                if field_obj.source_column and field_obj.source_column != col:
                    if field_obj.source_column not in field_obj.previous_column_names:
                        field_obj.previous_column_names = [*field_obj.previous_column_names, field_obj.source_column]
                    changed = True
                field_obj.source_workbook = mw
                field_obj.source_sheet = sheet_name
                field_obj.source_column = col
                field_obj.is_column_missing = False
                field_obj.save()
                if changed:
                    FieldConfigHistory.objects.create(
                        field=field_obj,
                        changed_by=actor,
                        change_summary=f"Updated source column mapping to '{col}'",
                        snapshot={"source_column": col},
                    )
            column_to_field[col] = field_obj

        # 2. Sync StudentMasterRecord rows with duplicate/missing accounting
        name_field = CertificateField.objects.filter(key="STUDENT_NAME").first()
        reg_field = CertificateField.objects.filter(key="REGISTER_NUMBER").first()
        dept_field = CertificateField.objects.filter(key="DEPARTMENT").first()
        email_field = CertificateField.objects.filter(key="STUDENT_EMAIL").first()
        batch_field = CertificateField.objects.filter(key="BATCH").first()
        grad_field = CertificateField.objects.filter(key="GRADUATION_YEAR").first()

        seen_regs: dict[str, int] = {}
        valid_rows = 0
        dup_rows = 0
        missing_rows = 0
        issues: list[dict[str, Any]] = []

        for row_num, row_dict in raw_rows:
            values_by_id: dict[str, str] = {}
            for col, fobj in column_to_field.items():
                values_by_id[str(fobj.id)] = row_dict.get(col, "")

            reg_no = values_by_id.get(str(reg_field.id), "").strip() if reg_field else ""
            full_name = values_by_id.get(str(name_field.id), "").strip() if name_field else ""
            dept = values_by_id.get(str(dept_field.id), "").strip() if dept_field else ""
            email = values_by_id.get(str(email_field.id), "").strip() if email_field else ""
            batch_label = values_by_id.get(str(batch_field.id), "").strip() if batch_field else ""
            grad_raw = values_by_id.get(str(grad_field.id), "").strip() if grad_field else ""
            grad_year: int | None = None
            if grad_raw:
                m_year = re.search(r"\b(19\d{2}|20\d{2}|21\d{2})\b", grad_raw)
                if m_year:
                    grad_year = int(m_year.group(1))
            if not batch_label and grad_year:
                batch_label = str(grad_year)

            row_issues: list[str] = []
            if not reg_no:
                missing_rows += 1
                row_issues.append("Missing registration number")
            elif reg_no.lower() in seen_regs:
                dup_rows += 1
                row_issues.append(f"Duplicate registration number (first seen on row {seen_regs[reg_no.lower()]})")
            else:
                seen_regs[reg_no.lower()] = row_num

            if not full_name:
                if not row_issues:
                    missing_rows += 1
                row_issues.append("Missing student name")

            if row_issues:
                issues.append({"row": row_num, "register_number": reg_no, "name": full_name, "issues": row_issues})
                if not reg_no:
                    continue  # Cannot index by empty registration_number in StudentMasterRecord
                if any(msg.startswith("Duplicate registration number") for msg in row_issues):
                    continue  # Never overwrite valid institutional record with ambiguous duplicate row

            if not row_issues:
                valid_rows += 1

            existing_rec = StudentMasterRecord.objects.filter(registration_number__iexact=reg_no).first()
            defaults = {
                "workbook": mw,
                "registration_number": reg_no,
                "full_name": full_name,
                "department": dept,
                "email": email,
                "batch_label": batch_label,
                "graduation_year": grad_year,
                "values_by_field_id": values_by_id,
                "raw_columns": row_dict,
                "row_number": row_num,
                "is_valid": len(row_issues) == 0,
                "import_issues": row_issues,
                "dataset_archived": False,
            }
            if existing_rec:
                for k_attr, v_attr in defaults.items():
                    setattr(existing_rec, k_attr, v_attr)
                if existing_rec.is_archived and existing_rec.dataset_archived:
                    existing_rec.is_archived = False
                    existing_rec.archived_at = None
                    existing_rec.archive_reason = ""
                existing_rec.save()
            else:
                StudentMasterRecord.objects.create(**defaults)

            User.objects.filter(
                registration_number__iexact=reg_no, role=UserRole.STUDENT, is_deleted=False
            ).update(full_name=full_name, department=dept, email=email)

        mw.selected_sheet = sheet_name
        mw.detected_headers = headers
        mw.duplicate_headers = dup_cols
        mw.total_rows = len(raw_rows)
        mw.valid_rows = valid_rows
        mw.duplicate_rows = dup_rows
        mw.missing_field_rows = missing_rows
        mw.import_issues = issues[:100]
        mw.import_status = "PARTIAL" if (dup_rows > 0 or missing_rows > 0 or len(dup_cols) > 0) else "IMPORTED"
        mw.save()

    return {
        "workbook_id": str(mw.id),
        "sheet_name": sheet_name,
        "headers": headers,
        "duplicate_headers": dup_cols,
        "total_rows": len(raw_rows),
        "valid_rows": valid_rows,
        "duplicate_rows": dup_rows,
        "missing_field_rows": missing_rows,
        "newly_discovered_fields": newly_discovered,
        "missing_columns_flagged": missing_columns_flagged,
        "issues": issues[:50],
    }
