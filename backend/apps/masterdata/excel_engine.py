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
    ("STUDENT_NAME", "Student Name", "student-information", FieldDataType.TEXT, True, False, False, True),
    ("REGISTER_NUMBER", "Register Number", "student-information", FieldDataType.REGISTER_NUMBER, True, False, False, True),
    ("DEPARTMENT", "Department", "department-information", FieldDataType.TEXT, False, False, False, True),
    ("STUDENT_EMAIL", "Email", "student-information", FieldDataType.EMAIL, False, False, False, True),
    ("CERTIFICATE_NUMBER", "Certificate Number", "certificate-information", FieldDataType.GENERATED_ID, True, True, False, True),
    ("EVENT_NAME", "Event Name", "event-information", FieldDataType.TEXT, False, True, False, True),
    ("EVENT_DATE", "Event Date", "event-information", FieldDataType.DATE, False, True, False, True),
    ("COURSE_NAME", "Course Name", "academic-information", FieldDataType.TEXT, False, False, False, True),
    ("FACULTY_NAME", "Faculty Name", "academic-information", FieldDataType.TEXT, False, True, False, True),
    ("BATCH", "Academic Batch", "academic-information", FieldDataType.TEXT, False, False, False, True),
    ("GRADUATION_YEAR", "Graduation Year", "academic-information", FieldDataType.NUMBER, False, False, False, True),
]

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_BATCH_RANGE_RE = re.compile(r"^(?:19|20)\d{2}\s*[-/]\s*(?:(?:19|20)?\d{2})$")
_ROMAN_YEAR_TOKENS = {"i", "ii", "iii", "iv", "v", "vi"}
_BOOLEAN_TOKENS = {"yes", "no", "true", "false", "y", "n", "paid", "unpaid"}

_STANDARD_SEED_META: dict[str, tuple[str, str, str, bool, bool, bool]] = {
    key: (label, cat_slug, dtype, mandatory, vis_stu, vis_fac)
    for key, label, cat_slug, dtype, mandatory, auto_gen, vis_stu, vis_fac in STANDARD_FIELDS_SEED
    if not auto_gen
}

_NORMALIZED_SYNONYMS: dict[str, str] = {
    # STUDENT_NAME
    "student name": "STUDENT_NAME",
    "name": "STUDENT_NAME",
    "full name": "STUDENT_NAME",
    "name of the student": "STUDENT_NAME",
    "name of student": "STUDENT_NAME",
    "candidate name": "STUDENT_NAME",
    "name of candidate": "STUDENT_NAME",
    "student s name": "STUDENT_NAME",
    "students name": "STUDENT_NAME",
    "applicant name": "STUDENT_NAME",
    "learner name": "STUDENT_NAME",
    "pupil name": "STUDENT_NAME",
    "trainee name": "STUDENT_NAME",
    "student full name": "STUDENT_NAME",
    "fullname": "STUDENT_NAME",
    "stud name": "STUDENT_NAME",
    # REGISTER_NUMBER
    "register number": "REGISTER_NUMBER",
    "register no": "REGISTER_NUMBER",
    "reg no": "REGISTER_NUMBER",
    "reg number": "REGISTER_NUMBER",
    "regd no": "REGISTER_NUMBER",
    "regd number": "REGISTER_NUMBER",
    "regno": "REGISTER_NUMBER",
    "reg id": "REGISTER_NUMBER",
    "registration number": "REGISTER_NUMBER",
    "registration no": "REGISTER_NUMBER",
    "roll number": "REGISTER_NUMBER",
    "roll no": "REGISTER_NUMBER",
    "roll": "REGISTER_NUMBER",
    "usn": "REGISTER_NUMBER",
    "hall ticket": "REGISTER_NUMBER",
    "hall ticket no": "REGISTER_NUMBER",
    "hall ticket number": "REGISTER_NUMBER",
    "ht no": "REGISTER_NUMBER",
    "ht number": "REGISTER_NUMBER",
    "student id": "REGISTER_NUMBER",
    "student code": "REGISTER_NUMBER",
    "student reg no": "REGISTER_NUMBER",
    "enrollment number": "REGISTER_NUMBER",
    "enrollment no": "REGISTER_NUMBER",
    "enrolment number": "REGISTER_NUMBER",
    "enrolment no": "REGISTER_NUMBER",
    "admission number": "REGISTER_NUMBER",
    "admission no": "REGISTER_NUMBER",
    "adm no": "REGISTER_NUMBER",
    "prn": "REGISTER_NUMBER",
    "matric number": "REGISTER_NUMBER",
    "matriculation no": "REGISTER_NUMBER",
    # DEPARTMENT
    "department": "DEPARTMENT",
    "dept": "DEPARTMENT",
    "dept name": "DEPARTMENT",
    "department name": "DEPARTMENT",
    "branch": "DEPARTMENT",
    "branch name": "DEPARTMENT",
    "discipline": "DEPARTMENT",
    "stream": "DEPARTMENT",
    "specialization": "DEPARTMENT",
    "major": "DEPARTMENT",
    "academic department": "DEPARTMENT",
    # STUDENT_EMAIL
    "email": "STUDENT_EMAIL",
    "e mail": "STUDENT_EMAIL",
    "student email": "STUDENT_EMAIL",
    "email id": "STUDENT_EMAIL",
    "e mail id": "STUDENT_EMAIL",
    "email address": "STUDENT_EMAIL",
    "mail": "STUDENT_EMAIL",
    "mail id": "STUDENT_EMAIL",
    "official email": "STUDENT_EMAIL",
    "student mail": "STUDENT_EMAIL",
    "institutional email": "STUDENT_EMAIL",
    "college email": "STUDENT_EMAIL",
    # COURSE_NAME
    "course name": "COURSE_NAME",
    "course": "COURSE_NAME",
    "course title": "COURSE_NAME",
    "degree": "COURSE_NAME",
    "degree name": "COURSE_NAME",
    "program": "COURSE_NAME",
    "programme": "COURSE_NAME",
    "program name": "COURSE_NAME",
    "programme name": "COURSE_NAME",
    # BATCH
    "batch": "BATCH",
    "batch label": "BATCH",
    "academic batch": "BATCH",
    "cohort": "BATCH",
    "academic year": "BATCH",
    "batch year": "BATCH",
    "joining batch": "BATCH",
    "session": "BATCH",
    # GRADUATION_YEAR
    "graduation year": "GRADUATION_YEAR",
    "grad year": "GRADUATION_YEAR",
    "grad yr": "GRADUATION_YEAR",
    "passing year": "GRADUATION_YEAR",
    "passout year": "GRADUATION_YEAR",
    "pass out year": "GRADUATION_YEAR",
    "year of passing": "GRADUATION_YEAR",
    "year of graduation": "GRADUATION_YEAR",
    "completion year": "GRADUATION_YEAR",
    "yop": "GRADUATION_YEAR",
    "passout": "GRADUATION_YEAR",
}
_KNOWN_HEADER_TO_KEY = _NORMALIZED_SYNONYMS


def _normalize_header_tokens(header: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(header or "").lower()).strip()


def _infer_standard_key_from_header(header: str) -> str | None:
    norm = _normalize_header_tokens(header)
    if not norm:
        return None
    return _KNOWN_HEADER_TO_KEY.get(norm)


def _select_header_row(candidate_rows: list[tuple[int, tuple[Any, ...]]]) -> tuple[int, tuple[Any, ...]]:
    """Select the real header row from the top rows of a worksheet, skipping title banners/blanks."""
    if not candidate_rows:
        return 1, ()
    max_cols_seen = max(
        sum(1 for c in r if _cell_to_str(c) != "")
        for _, r in candidate_rows
    )
    best_score = -10**9
    best_entry = candidate_rows[0]

    for row_num, raw_tuple in candidate_rows:
        vals = [_cell_to_str(c) for c in raw_tuple]
        non_empty = [v for v in vals if v]
        n_cols = len(non_empty)
        if n_cols == 0:
            continue

        syn_hits = sum(1 for v in non_empty if _infer_standard_key_from_header(v) is not None)
        email_hits = sum(1 for v in non_empty if _EMAIL_RE.fullmatch(v))
        pure_num_hits = sum(1 for v in non_empty if re.fullmatch(r"-?\d+(?:\.\d+)?", v))
        distinct_text = len({v.casefold() for v in non_empty if not re.fullmatch(r"-?\d+(?:\.\d+)?", v)})

        score = syn_hits * 25 + min(n_cols, 40) * 3 + distinct_text * 2 - pure_num_hits * 6
        if email_hits > 0:
            score -= 100
        if n_cols == 1 and max_cols_seen >= 2:
            score -= 80
        # Slight tie-breaker favoring earlier rows (preserves standard Row 1 headers)
        score -= row_num

        if score > best_score:
            best_score = score
            best_entry = (row_num, raw_tuple)
    return best_entry


def _infer_missing_standard_keys_from_samples(
    headers: list[str],
    raw_rows: list[tuple[int, dict[str, str]]],
    initial_mapping: dict[str, str],
) -> dict[str, str]:
    """Infer core student identity columns from sample cell values when headers are non-standard."""
    if not raw_rows:
        return {}
    sample_rows = [rd for _, rd in raw_rows[:50]]
    col_samples: dict[str, list[str]] = {
        h: [rd.get(h, "").strip() for rd in sample_rows if rd.get(h, "").strip()]
        for h in headers
    }
    claimed_cols = {col for col, key in initial_mapping.items() if key}
    assigned_keys = {key for key in initial_mapping.values() if key}
    inferred: dict[str, str] = {}

    def _claim(col: str, std_key: str) -> None:
        claimed_cols.add(col)
        assigned_keys.add(std_key)
        inferred[col] = std_key

    # 1. STUDENT_EMAIL by @domain pattern
    if "STUDENT_EMAIL" not in assigned_keys:
        best_col, best_score = None, 0.0
        for h in headers:
            if h in claimed_cols:
                continue
            vals = col_samples[h]
            if not vals:
                continue
            norm_h = _normalize_header_tokens(h)
            if any(w in norm_h.split() for w in ("guardian", "parent", "father", "mother", "mentor")):
                continue
            ratio = sum(1 for v in vals if _EMAIL_RE.fullmatch(v)) / len(vals)
            if ratio >= 0.70 and ratio > best_score:
                best_score = ratio
                best_col = h
        if best_col:
            _claim(best_col, "STUDENT_EMAIL")

    # 2. GRADUATION_YEAR & BATCH (claimed before REGISTER_NUMBER so 4-digit years aren't confused)
    if "GRADUATION_YEAR" not in assigned_keys:
        best_col, best_score = None, 0.0
        for h in headers:
            if h in claimed_cols:
                continue
            vals = col_samples[h]
            if not vals:
                continue
            yr_ratio = sum(1 for v in vals if re.fullmatch(r"(?:19|20|21)\d{2}", v)) / len(vals)
            if yr_ratio >= 0.75:
                norm_h = _normalize_header_tokens(h)
                bonus = 0.25 if any(k in norm_h for k in ("grad", "pass", "year", "yop", "batch", "comp")) else 0.0
                if yr_ratio + bonus > best_score:
                    best_score = yr_ratio + bonus
                    best_col = h
        if best_col:
            _claim(best_col, "GRADUATION_YEAR")

    if "BATCH" not in assigned_keys:
        for h in headers:
            if h in claimed_cols:
                continue
            vals = col_samples[h]
            if vals and (sum(1 for v in vals if _BATCH_RANGE_RE.fullmatch(v)) / len(vals)) >= 0.75:
                _claim(h, "BATCH")
                break

    # 3. REGISTER_NUMBER by unique alphanumeric/numeric ID shape (ignoring phone/pin/year/score columns)
    _non_reg_tokens = {
        "phone", "mobile", "contact", "whatsapp", "tel", "guardian", "parent", "pin", "pincode",
        "zip", "postal", "salary", "fee", "fees", "amount", "cgpa", "gpa", "percentile",
        "percent", "percentage", "attendance", "days", "hours", "score", "marks", "year", "age",
    }
    if "REGISTER_NUMBER" not in assigned_keys:
        best_col, best_score = None, 0.0
        for h in headers:
            if h in claimed_cols:
                continue
            vals = col_samples[h]
            if not vals:
                continue
            norm_tokens = set(_normalize_header_tokens(h).split())
            if norm_tokens & _non_reg_tokens:
                continue
            valid_id_cnt = sum(
                1
                for v in vals
                if 5 <= len(v) <= 24
                and " " not in v
                and "@" not in v
                and "." not in v
                and any(c.isdigit() for c in v)
                and not re.fullmatch(r"(?:19|20|21)\d{2}", v)
            )
            id_ratio = valid_id_cnt / len(vals)
            uniq_ratio = len({v.casefold() for v in vals}) / len(vals)
            if id_ratio >= 0.80 and (len(vals) == 1 or uniq_ratio >= 0.85):
                bonus = 0.4 if (norm_tokens & {"reg", "regd", "regno", "roll", "id", "no", "num", "number", "code", "usn", "ht", "prn", "matric", "enroll", "enrol", "adm"}) else 0.0
                score = id_ratio + uniq_ratio + bonus
                if score > best_score:
                    best_score = score
                    best_col = h
        if best_col:
            _claim(best_col, "REGISTER_NUMBER")

    # 4. STUDENT_NAME by multi-letter alphabetic person names
    _non_name_tokens = {
        "guardian", "parent", "father", "mother", "mentor", "faculty", "guide", "advisor", "teacher",
        "address", "street", "city", "state", "department", "dept", "branch", "course", "program",
        "programme", "project", "title", "topic", "club", "activity", "scholarship", "hostel",
        "role", "status", "section", "company", "organization", "employer", "category", "quota",
        "year", "fee", "fees", "arrear", "arrears", "hackathon", "internship", "batch",
    }
    if "STUDENT_NAME" not in assigned_keys:
        best_col, best_score = None, 0.0
        for h in headers:
            if h in claimed_cols:
                continue
            vals = col_samples[h]
            if not vals:
                continue
            norm_tokens = set(_normalize_header_tokens(h).split())
            if norm_tokens & _non_name_tokens:
                continue
            name_like = 0
            multi_word = 0
            for v in vals:
                vl = v.casefold()
                if "@" in v or any(ch.isdigit() for ch in v):
                    continue
                if vl in _BOOLEAN_TOKENS or vl in _ROMAN_YEAR_TOKENS or len(v) < 3:
                    continue
                alpha_only = re.sub(r"[^a-zA-Z\s.\-']", "", v).strip()
                if len(alpha_only) >= max(3, int(len(v) * 0.7)):
                    name_like += 1
                    if " " in v.strip():
                        multi_word += 1
            ratio = name_like / len(vals)
            uniq_ratio = len({v.casefold() for v in vals}) / len(vals)
            if ratio >= 0.75 and (len(vals) == 1 or uniq_ratio >= 0.50) and (multi_word > 0 or (norm_tokens & {"student", "name", "candidate", "applicant", "learner", "pupil"})):
                bonus = 0.4 if (norm_tokens & {"student", "name", "candidate", "applicant", "learner", "pupil"}) else 0.0
                mw_bonus = 0.3 * (multi_word / len(vals))
                score = ratio + uniq_ratio + bonus + mw_bonus
                if score > best_score:
                    best_score = score
                    best_col = h
        if best_col:
            _claim(best_col, "STUDENT_NAME")

    # 5. DEPARTMENT by academic department keywords or recognized department codes
    _dept_header_tokens = {
        "dept", "department", "branch", "stream", "division", "discipline", "school",
    }
    _dept_value_codes = {
        "cse", "ece", "eee", "it", "mech", "mechanical", "civil", "ai&ds", "aids", "aiml",
        "cs", "bca", "mca", "bba", "mba", "biotech", "chemical", "aerospace", "mechatronics",
    }
    if "DEPARTMENT" not in assigned_keys:
        best_col, best_score = None, 0.0
        for h in headers:
            if h in claimed_cols:
                continue
            vals = col_samples[h]
            if not vals:
                continue
            norm_tokens = set(_normalize_header_tokens(h).split())
            if norm_tokens & _dept_header_tokens and not (norm_tokens & {"mentor", "faculty", "advisor", "hod"}):
                code_hits = sum(1 for v in vals if 2 <= len(v) <= 48 and "@" not in v)
                if code_hits == len(vals):
                    score = 2.0
                    if score > best_score:
                        best_score = score
                        best_col = h
                    continue
            code_ratio = sum(
                1 for v in vals if re.sub(r"[^a-z0-9&]+", "", v.lower()) in _dept_value_codes
            ) / len(vals)
            if code_ratio >= 0.60 and code_ratio > best_score:
                best_score = code_ratio
                best_col = h
        if best_col:
            _claim(best_col, "DEPARTMENT")

    return inferred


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
            preview_rows = [(idx, r) for idx, r in enumerate(ws.iter_rows(values_only=True), start=1) if idx <= 15]
            _, hdr_row = _select_header_row(preview_rows)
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


def inspect_workbook_sheet_columns(
    mw: MasterWorkbook,
    sheet_name: str | None = None,
    workbook_password: str | None = None,
) -> tuple[str, list[str], list[str]]:
    """Inspect column headers for a specific sheet inside an encrypted workbook."""
    target_sheet = (sheet_name or mw.selected_sheet or (mw.sheet_names[0] if mw.sheet_names else "")).strip()
    if not target_sheet:
        return "", [], []
    raw_bytes = load_decrypted_workbook_bytes(mw)
    wb = _open_workbook_in_memory(raw_bytes, password=workbook_password)
    try:
        if target_sheet not in wb.sheetnames:
            raise ValueError(f"Worksheet '{target_sheet}' not found.")
        ws = wb[target_sheet]
        preview_rows = [(idx, r) for idx, r in enumerate(ws.iter_rows(values_only=True), start=1) if idx <= 15]
        _, hdr_row = _select_header_row(preview_rows)
        if not hdr_row:
            return target_sheet, [], []
        headers, dup_cols = _disambiguate_headers(hdr_row)
        return target_sheet, headers, dup_cols
    finally:
        wb.close()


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
    student_visible_columns: list[str] | set[str] | tuple[str, ...] | None = None,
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
        rows_iter = enumerate(ws.iter_rows(values_only=True), start=1)
        preview_rows: list[tuple[int, tuple[Any, ...]]] = []
        for idx, r in rows_iter:
            preview_rows.append((idx, r))
            if idx >= 15:
                break
        if not preview_rows:
            raise ValueError(f"Worksheet '{sheet_name}' is empty.")

        hdr_row_num, hdr_row = _select_header_row(preview_rows)
        if not hdr_row or not any(_cell_to_str(c) != "" for c in hdr_row):
            raise ValueError(f"Worksheet '{sheet_name}' does not contain readable column headers.")

        headers, dup_cols = _disambiguate_headers(hdr_row)

        raw_rows: list[tuple[int, dict[str, str]]] = []
        # Include any rows after hdr_row_num already read during preview, then stream the remainder
        for r_idx, r in preview_rows:
            if r_idx <= hdr_row_num:
                continue
            if not r or not any(c is not None and str(c).strip() != "" for c in r):
                continue
            row_dict = {headers[i]: _cell_to_str(r[i] if i < len(r) else None) for i in range(len(headers))}
            raw_rows.append((r_idx, row_dict))
        for r_idx, r in rows_iter:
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

        # Resolve standard keys via explicit overrides -> normalized header synonyms -> sample content inference
        initial_map: dict[str, str] = {}
        used_std_keys: set[str] = set()
        for col in headers:
            override_k = (column_overrides or {}).get(col)
            syn_k = _infer_standard_key_from_header(col)
            cand_k = override_k or syn_k
            if cand_k and cand_k not in used_std_keys:
                initial_map[col] = cand_k
                used_std_keys.add(cand_k)
            elif override_k:
                initial_map[col] = override_k

        inferred_content_map = _infer_missing_standard_keys_from_samples(headers, raw_rows, initial_map)
        auto_mapped_standard_fields: dict[str, str] = {}

        has_explicit_stu_vis = student_visible_columns is not None
        vis_norm_set = {str(x).strip().casefold() for x in (student_visible_columns or []) if str(x).strip()}
        vis_key_set = {_normalize_field_key(str(x)) for x in (student_visible_columns or []) if str(x).strip()}

        def _is_col_student_visible(col_hdr: str, key_str: str) -> bool:
            if not has_explicit_stu_vis:
                return False
            return (
                col_hdr.strip().casefold() in vis_norm_set
                or key_str.casefold() in vis_norm_set
                or key_str in vis_key_set
                or _normalize_field_key(col_hdr) in vis_key_set
            )

        column_to_field: dict[str, CertificateField] = {}
        for col in headers:
            std_key = initial_map.get(col) or inferred_content_map.get(col)
            if std_key:
                auto_mapped_standard_fields[std_key] = col
            target_key = std_key or _normalize_field_key(col)
            samples = [rd[col] for _, rd in raw_rows[:20]]
            stu_vis_choice = _is_col_student_visible(col, target_key)

            field_obj = CertificateField.objects.filter(key=target_key).first()
            if field_obj is None and not std_key:
                field_obj = CertificateField.objects.filter(source_column=col).first()

            if field_obj is None:
                std_meta = _STANDARD_SEED_META.get(target_key)
                if std_meta:
                    std_label, cat_slug, std_dtype, std_mand, std_vis_stu, std_vis_fac = std_meta
                    field_obj = CertificateField.objects.create(
                        key=target_key,
                        label=std_label,
                        category=cat_map.get(cat_slug, custom_cat),
                        data_type=std_dtype,
                        source_workbook=mw,
                        source_sheet=sheet_name,
                        source_column=col,
                        is_mandatory=std_mand,
                        is_system_standard=True,
                        visible_to_student=stu_vis_choice if has_explicit_stu_vis else std_vis_stu,
                        visible_to_faculty=std_vis_fac,
                        usable_in_certificate=True,
                        exportable=True,
                    )
                    dtype = std_dtype
                else:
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
                        visible_to_student=stu_vis_choice if has_explicit_stu_vis else False,
                        visible_to_faculty=not is_sensitive,
                        usable_in_certificate=True,
                        exportable=not is_sensitive,
                    )
                newly_discovered.append(field_obj.key)
                FieldConfigHistory.objects.create(
                    field=field_obj,
                    changed_by=actor,
                    change_summary=f"Auto-discovered from '{mw.original_filename}' ({sheet_name})",
                    snapshot={"source_column": col, "data_type": dtype, "visible_to_student": field_obj.visible_to_student},
                )
            else:
                changed = False
                vis_changed = has_explicit_stu_vis and (field_obj.visible_to_student != stu_vis_choice)
                if field_obj.source_column and field_obj.source_column != col:
                    if field_obj.source_column not in field_obj.previous_column_names:
                        field_obj.previous_column_names = [*field_obj.previous_column_names, field_obj.source_column]
                    changed = True
                field_obj.source_workbook = mw
                field_obj.source_sheet = sheet_name
                field_obj.source_column = col
                field_obj.is_column_missing = False
                if vis_changed:
                    field_obj.visible_to_student = stu_vis_choice
                field_obj.save()
                if changed or vis_changed:
                    FieldConfigHistory.objects.create(
                        field=field_obj,
                        changed_by=actor,
                        change_summary=(
                            f"Updated Student visibility to {stu_vis_choice} during import of '{col}'"
                            if vis_changed and not changed
                            else f"Updated source column mapping to '{col}'"
                        ),
                        snapshot={"source_column": col, "visible_to_student": field_obj.visible_to_student},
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
        "header_row_number": hdr_row_num,
        "headers": headers,
        "duplicate_headers": dup_cols,
        "auto_mapped_standard_fields": auto_mapped_standard_fields,
        "total_rows": len(raw_rows),
        "valid_rows": valid_rows,
        "duplicate_rows": dup_rows,
        "missing_field_rows": missing_rows,
        "newly_discovered_fields": newly_discovered,
        "missing_columns_flagged": missing_columns_flagged,
        "columns": [
            {
                "column_name": col,
                "field_id": str(column_to_field[col].id),
                "field_key": column_to_field[col].key,
                "field_label": column_to_field[col].label,
                "data_type": column_to_field[col].data_type,
                "visible_to_student": column_to_field[col].visible_to_student,
            }
            for col in headers
        ],
        "issues": issues[:50],
    }
