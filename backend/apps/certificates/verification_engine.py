"""Dynamic side-by-side verification engine comparing student answers against official records."""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime
from typing import Any

from apps.accounts.models import FacultyPermission, User, UserRole
from apps.certificates.models import CertificateRequest, QuestionDefinition
from apps.masterdata.connector_service import (
    fetch_official_records_for_user,
    get_connector_config,
    get_permitted_field_keys_for_user,
)
from apps.masterdata.models import CertificateField, FieldDataType, StudentMasterRecord

_DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d", "%d.%m.%Y", "%m/%d/%Y")


def _clean_text(val: Any) -> str:
    if val is None:
        return ""
    s = unicodedata.normalize("NFKC", str(val))
    return re.sub(r"\s+", " ", s).strip()


def _parse_bool(val: str) -> bool | None:
    v = _clean_text(val).casefold()
    if v in ("yes", "y", "true", "1", "paid", "completed"):
        return True
    if v in ("no", "n", "false", "0", "unpaid", "not paid", "pending"):
        return False
    return None


def _parse_date(val: str) -> str | None:
    s = _clean_text(val)
    if not s:
        return None
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return None


def _parse_number(val: str) -> float | None:
    s = _clean_text(val).rstrip("%").replace(",", "").strip()
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def compare_values(official_val: str, student_val: str, data_type: str = "text") -> str:
    """Compare official and student values after normalizing harmless formatting differences.

    Returns 'MATCH' or 'MISMATCH'. Never treats missing values as a match.
    """
    off_clean = _clean_text(official_val)
    stu_clean = _clean_text(student_val)
    if not off_clean or not stu_clean:
        return "MISMATCH"

    if data_type == FieldDataType.BOOLEAN:
        ob = _parse_bool(off_clean)
        sb = _parse_bool(stu_clean)
        if ob is not None and sb is not None:
            return "MATCH" if ob == sb else "MISMATCH"

    if data_type == FieldDataType.DATE:
        od = _parse_date(off_clean)
        sd = _parse_date(stu_clean)
        if od is not None and sd is not None:
            return "MATCH" if od == sd else "MISMATCH"

    if data_type in (FieldDataType.NUMBER, FieldDataType.DECIMAL, FieldDataType.CURRENCY):
        on = _parse_number(off_clean)
        sn = _parse_number(stu_clean)
        if on is not None and sn is not None:
            return "MATCH" if abs(on - sn) < 1e-6 else "MISMATCH"

    if data_type == FieldDataType.REGISTER_NUMBER:
        # Preserve leading zeros strictly! Only case-insensitive whitespace trim.
        return "MATCH" if off_clean.casefold() == stu_clean.casefold() else "MISMATCH"

    # Also handle numeric/percentage strings even if field type is text (e.g. "85%" vs "85")
    if off_clean.endswith("%") or stu_clean.endswith("%"):
        on = _parse_number(off_clean)
        sn = _parse_number(stu_clean)
        if on is not None and sn is not None:
            return "MATCH" if abs(on - sn) < 1e-6 else "MISMATCH"

    return "MATCH" if off_clean.casefold() == stu_clean.casefold() else "MISMATCH"


def _is_condition_applicable(q: QuestionDefinition, answers_by_qid: dict[str, dict]) -> bool:
    rule = q.conditional_rule_json or {}
    parent_qid = str(rule.get("depends_on_question_id", "")).strip()
    expected = _clean_text(rule.get("equals", ""))
    if not parent_qid or not expected:
        return True
    parent_ans = _clean_text((answers_by_qid.get(parent_qid) or {}).get("answer", ""))
    return parent_ans.casefold() == expected.casefold()


def build_verification_report(req_obj: CertificateRequest, viewer: User) -> dict[str, Any]:
    """Build the complete 7-section verification report for a CertificateRequest."""
    stu = req_obj.student
    reg_no = stu.registration_number

    questions = list(
        QuestionDefinition.objects.select_related("mapped_workbook")
        .filter(
            certificate_type=req_obj.certificate_type,
            version=req_obj.question_version,
            is_active=True,
        )
        .order_by("order", "id")
    )

    answers_list = req_obj.answers_json or []
    answers_by_qid = {str(a.get("question_id", "")): a for a in answers_list if a.get("question_id")}

    # Determine all mapped field keys + standard core fields
    mapped_keys = {"REGISTER_NUMBER", "STUDENT_NAME", "DEPARTMENT", "STUDENT_EMAIL"}
    for q in questions:
        if q.mapped_field_key:
            mapped_keys.add(q.mapped_field_key)

    fields_by_key = {
        f.key: f
        for f in CertificateField.objects.filter(key__in=list(mapped_keys), is_enabled=True)
    }
    all_fields_by_key = {
        f.key: f
        for f in CertificateField.objects.all()
    }
    fields_by_source_col = {
        f.source_column.strip().casefold(): f
        for f in all_fields_by_key.values()
        if (f.source_column or "").strip()
    }

    connector_cfg = get_connector_config()
    lookup = fetch_official_records_for_user(
        user=viewer,
        register_numbers=[reg_no] if reg_no else [],
        requested_fields=list(mapped_keys),
    )

    connector_available = lookup["available"]
    using_local_connector = bool(connector_cfg.is_enabled or lookup.get("source") == "local_connector")

    # Never query local StudentMasterRecord / raw_columns when Local Connector routing is active
    student_master_rec = (
        StudentMasterRecord.objects.select_related("workbook")
        .filter(registration_number__iexact=reg_no)
        .first()
        if (reg_no and not using_local_connector and connector_available)
        else None
    )

    fp = FacultyPermission.objects.filter(faculty=viewer).first() if viewer.role == UserRole.FACULTY else None
    permitted_all = set(get_permitted_field_keys_for_user(viewer))
    faculty_allowed_set = (
        {str(k).strip() for k in (fp.allowed_view_field_keys or []) if str(k).strip()}
        if fp is not None
        else set()
    )

    def _is_field_permitted(fkey: str = "", mapped_column: str = "") -> bool:
        if viewer.role == UserRole.ADMIN:
            return True
        if viewer.role != UserRole.FACULTY or fp is None:
            return False
        matched_field = all_fields_by_key.get(fkey) if fkey else None
        if matched_field is None and mapped_column:
            matched_field = fields_by_source_col.get(mapped_column.strip().casefold())
        eff_key = matched_field.key if matched_field is not None else (fkey or "")
        if matched_field is not None and not matched_field.is_enabled:
            return False
        if matched_field is not None and not matched_field.visible_to_faculty:
            return False
        if faculty_allowed_set:
            if not eff_key or eff_key not in faculty_allowed_set:
                return False
            if matched_field is not None and eff_key not in permitted_all:
                return False
            return True
        if matched_field is not None and eff_key not in permitted_all:
            return False
        return True
    official_record_status = "UNAVAILABLE"
    official_fields: dict[str, str] = {}

    if not connector_available:
        official_record_status = "UNAVAILABLE"
    elif reg_no and reg_no in lookup.get("duplicates", []):
        official_record_status = "DUPLICATE"
    elif reg_no and reg_no in lookup.get("records", {}):
        rec_info = lookup["records"][reg_no]
        official_record_status = rec_info.get("status", "FOUND")
        official_fields = {
            k: v
            for k, v in (rec_info.get("fields", {}) or {}).items()
            if _is_field_permitted(fkey=str(k))
        }
    else:
        official_record_status = "NOT_FOUND"

    # Build side-by-side comparison rows
    comparison_rows: list[dict[str, Any]] = []
    missing_items: list[dict[str, str]] = []
    additional_count = 0
    mismatch_count = 0
    match_count = 0

    # Core identity rows first
    core_pairs = [
        ("Register number", "REGISTER_NUMBER", reg_no, FieldDataType.REGISTER_NUMBER),
        ("Student name", "STUDENT_NAME", stu.full_name, FieldDataType.TEXT),
        ("Department", "DEPARTMENT", stu.department, FieldDataType.TEXT),
    ]
    for label, fkey, stu_val, dtype in core_pairs:
        if not _is_field_permitted(fkey=fkey):
            comparison_rows.append(
                {
                    "question": label,
                    "field_key": fkey,
                    "mapped_column": label,
                    "official_value": None,
                    "student_value": stu_val or "",
                    "status": "RESTRICTED",
                    "comparison_category": "UNAVAILABLE",
                    "status_label": "Restricted for Reviewer",
                }
            )
            continue

        if not connector_available:
            comparison_rows.append(
                {
                    "question": label,
                    "field_key": fkey,
                    "mapped_column": label,
                    "official_value": None,
                    "student_value": stu_val or "",
                    "status": "UNAVAILABLE",
                    "comparison_category": "UNAVAILABLE",
                    "status_label": "Unavailable",
                }
            )
            continue

        field_exists = fkey in fields_by_key or fkey in official_fields
        off_val = official_fields.get(fkey, "")
        cat = "MISSING"
        if not field_exists:
            status_code = "NOT_IN_DATABASE"
            status_label = "Not in Master Database"
            cat = "ADDITIONAL"
        elif not _clean_text(off_val) and not _clean_text(stu_val):
            status_code = "MISSING_BOTH"
            status_label = "Missing in both"
            missing_items.append({"field": label, "issue": "Missing in both student profile and official database"})
        elif not _clean_text(off_val):
            status_code = "MISSING_IN_DATABASE"
            status_label = "Missing in Master Database"
            missing_items.append({"field": label, "issue": "Missing in official database"})
        elif not _clean_text(stu_val):
            status_code = "MISSING_IN_STUDENT"
            status_label = "Missing in student submission"
            missing_items.append({"field": label, "issue": "Student value is missing"})
        else:
            cmp = compare_values(off_val, stu_val, dtype)
            if cmp == "MATCH":
                status_code = "MATCH"
                status_label = "Matches Official Data"
                cat = "MATCH"
                match_count += 1
            else:
                status_code = "MISMATCH"
                status_label = "Mismatch"
                cat = "MISMATCH"
                mismatch_count += 1

        comparison_rows.append(
            {
                "question": label,
                "field_key": fkey,
                "mapped_column": label,
                "official_value": off_val if field_exists else None,
                "student_value": stu_val or "",
                "status": status_code,
                "comparison_category": cat,
                "status_label": status_label,
            }
        )

    # Configured certificate questions
    additional_info_items: list[dict[str, Any]] = []
    for q in questions:
        qid = str(q.id)
        ans_entry = answers_by_qid.get(qid) or {}
        stu_ans = str(ans_entry.get("answer", "") or "")
        applicable = _is_condition_applicable(q, answers_by_qid)

        if not applicable:
            comparison_rows.append(
                {
                    "question": q.question_text,
                    "field_key": q.mapped_field_key or "",
                    "mapped_column": q.mapped_column_name or "",
                    "official_value": None,
                    "student_value": "Not applicable",
                    "status": "NOT_APPLICABLE",
                    "comparison_category": "ADDITIONAL",
                    "status_label": "Not applicable",
                }
            )
            continue

        has_mapping = bool(q.mapped_field_key or q.mapped_column_name)
        if q.is_additional_info or not has_mapping:
            additional_info_items.append({"question": q.question_text, "answer": stu_ans})

        if not has_mapping:
            if q.requires_human_judgment:
                status_code, status_label, cat = "HUMAN_JUDGMENT", "Requires Manual Review", "MANUAL_REVIEW"
            elif q.is_additional_info or _clean_text(stu_ans):
                status_code, status_label, cat = "NOT_IN_DATABASE", "Additional Student Information", "ADDITIONAL"
                additional_count += 1
            else:
                status_code, status_label, cat = "MISSING_IN_STUDENT", "Missing in Student Submission", "MISSING"
                if q.is_required:
                    missing_items.append({"field": q.question_text, "issue": "Student did not answer"})

            comparison_rows.append(
                {
                    "question": q.question_text,
                    "field_key": "",
                    "mapped_column": "",
                    "official_value": None,
                    "student_value": stu_ans,
                    "status": status_code,
                    "comparison_category": cat,
                    "status_label": status_label,
                }
            )
            continue

        fkey = q.mapped_field_key
        mapped_col = q.mapped_column_name or (fields_by_key[fkey].source_column if fkey in fields_by_key else "") or fkey
        fobj = fields_by_key.get(fkey) if fkey else None
        dtype = fobj.data_type if fobj else ("boolean" if q.answer_type == "yes_no" else q.answer_type if q.answer_type in ("date", "number", "email") else "text")

        if not connector_available:
            comparison_rows.append(
                {
                    "question": q.question_text,
                    "field_key": fkey,
                    "mapped_column": mapped_col,
                    "official_value": None,
                    "student_value": stu_ans,
                    "status": "UNAVAILABLE",
                    "comparison_category": "UNAVAILABLE",
                    "status_label": "Official DB Unavailable",
                }
            )
            continue

        # Check reviewer field-level permissions before inspecting official records or raw_columns
        if not _is_field_permitted(fkey=fkey, mapped_column=mapped_col):
            comparison_rows.append(
                {
                    "question": q.question_text,
                    "field_key": fkey,
                    "mapped_column": mapped_col,
                    "official_value": None,
                    "student_value": stu_ans,
                    "status": "RESTRICTED",
                    "comparison_category": "UNAVAILABLE",
                    "status_label": "Restricted for Reviewer",
                }
            )
            continue

        # Safely check deleted mapped dataset or missing column
        if q.mapped_workbook and q.mapped_workbook.is_deleted:
            comparison_rows.append(
                {
                    "question": q.question_text,
                    "field_key": fkey,
                    "mapped_column": mapped_col,
                    "official_value": None,
                    "student_value": stu_ans,
                    "status": "DATASET_DELETED",
                    "comparison_category": "MISSING",
                    "status_label": f"Mapped Dataset Deleted ({q.mapped_workbook.original_filename})",
                }
            )
            missing_items.append({"field": q.question_text, "issue": f"Linked dataset '{q.mapped_workbook.original_filename}' was removed"})
            continue

        # Enforce mapped_workbook_id matching when resolving records via local database
        workbook_mismatch = (
            bool(q.mapped_workbook_id)
            and not using_local_connector
            and (student_master_rec is None or student_master_rec.workbook_id != q.mapped_workbook_id)
        )
        if workbook_mismatch:
            comparison_rows.append(
                {
                    "question": q.question_text,
                    "field_key": fkey,
                    "mapped_column": mapped_col,
                    "official_value": None,
                    "student_value": stu_ans,
                    "status": "NOT_IN_DATABASE",
                    "comparison_category": "MISSING",
                    "status_label": f"Student record not in mapped dataset ({q.mapped_workbook.original_filename})",
                }
            )
            missing_items.append({"field": q.question_text, "issue": f"Student record is not part of linked dataset '{q.mapped_workbook.original_filename}'"})
            continue

        # Resolve official value from permitted connector/official fields first; raw_columns fallback ONLY when local connector is disabled
        off_val = official_fields.get(fkey, "") if fkey else ""
        field_in_db = bool(fobj is not None and not fobj.is_column_missing)

        if (
            not using_local_connector
            and (not off_val or not field_in_db)
            and q.mapped_column_name
            and student_master_rec
            and not student_master_rec.is_archived
            and not student_master_rec.dataset_archived
            and (not student_master_rec.workbook or not student_master_rec.workbook.is_deleted)
        ):
            raw_cols = student_master_rec.raw_columns or {}
            if q.mapped_column_name in raw_cols:
                off_val = str(raw_cols.get(q.mapped_column_name) or "")
                field_in_db = True
            else:
                # Case-insensitive fallback if Excel column casing shifted
                for rk, rv in raw_cols.items():
                    if rk.strip().casefold() == q.mapped_column_name.strip().casefold():
                        off_val = str(rv or "")
                        field_in_db = True
                        break

        if not field_in_db:
            status_code, status_label, cat = "NOT_IN_DATABASE", f"Column '{mapped_col}' Missing in Dataset", "MISSING"
            missing_items.append({"field": q.question_text, "issue": f"Column '{mapped_col}' not found in student's Master Data"})
        elif q.requires_human_judgment:
            status_code, status_label, cat = "HUMAN_JUDGMENT", "Requires Manual Review", "MANUAL_REVIEW"
        elif _clean_text(off_val) and not _clean_text(stu_ans):
            status_code, status_label, cat = "MISSING_IN_STUDENT", "Missing in Student Submission", "MISSING"
            missing_items.append({"field": q.question_text, "issue": "Official value exists, but student did not answer"})
        elif _clean_text(stu_ans) and not _clean_text(off_val):
            status_code, status_label, cat = "MISSING_IN_DATABASE", "Missing in Master Database", "MISSING"
            missing_items.append({"field": q.question_text, "issue": "Student answered, but official database cell is empty"})
        elif not _clean_text(stu_ans) and not _clean_text(off_val):
            status_code, status_label, cat = "MISSING_BOTH", "Missing in both", "MISSING"
            missing_items.append({"field": q.question_text, "issue": "Missing in both sources"})
        else:
            cmp = compare_values(off_val, stu_ans, dtype)
            if cmp == "MATCH":
                status_code, status_label, cat = "MATCH", "Matches Official Data", "MATCH"
                match_count += 1
            else:
                status_code, status_label, cat = "MISMATCH", "Mismatch", "MISMATCH"
                mismatch_count += 1

        comparison_rows.append(
            {
                "question": q.question_text,
                "field_key": fkey,
                "mapped_column": mapped_col,
                "official_value": off_val if field_in_db else None,
                "student_value": stu_ans,
                "status": status_code,
                "comparison_category": cat,
                "status_label": status_label,
            }
        )

    return {
        "connector_available": connector_available,
        "connector_error": lookup.get("error", ""),
        "official_source": lookup.get("source", ""),
        "official_record_status": official_record_status,
        "summary": {
            "matches": match_count,
            "mismatches": mismatch_count,
            "missing_count": len(missing_items),
            "additional_count": additional_count,
        },
        "sections": {
            "student_information": {
                "full_name": stu.full_name,
                "registration_number": reg_no,
                "department": stu.department,
                "email": stu.email,
                "certificate_type": req_obj.certificate_type.name,
                "reference_number": req_obj.reference_number,
                "submitted_at": req_obj.submitted_at.isoformat(),
            },
            "official_database_information": {
                "available": connector_available,
                "record_status": official_record_status,
                "fields": official_fields,
            },
            "student_responses": answers_list,
            "side_by_side_verification": comparison_rows,
            "missing_information": missing_items,
            "additional_information_and_documents": {
                "additional_responses": additional_info_items,
                "attachments": [
                    {
                        "id": str(att.id),
                        "filename": att.original_filename,
                        "size_bytes": att.size_bytes,
                        "uploaded_at": att.uploaded_at.isoformat(),
                    }
                    for att in req_obj.attachments.all()
                ],
            },
            "faculty_decision": {
                "status": req_obj.status,
                "status_label": req_obj.get_status_display(),
                "reviewed_by": req_obj.reviewed_by.full_name if req_obj.reviewed_by else None,
                "reviewed_at": req_obj.reviewed_at.isoformat() if req_obj.reviewed_at else None,
                "faculty_comments": req_obj.faculty_comments,
                "rejection_reason": req_obj.rejection_reason,
                "internal_notes": req_obj.internal_notes,
                "mismatch_flagged": req_obj.mismatch_flagged,
                "mismatch_flag_reason": req_obj.mismatch_flag_reason,
                "mismatch_flagged_at": req_obj.mismatch_flagged_at.isoformat() if req_obj.mismatch_flagged_at else None,
            },
        },
    }
