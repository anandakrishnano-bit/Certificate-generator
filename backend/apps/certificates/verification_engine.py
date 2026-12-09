"""Dynamic side-by-side verification engine comparing student answers against official records."""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime
from typing import Any

from apps.accounts.models import User
from apps.certificates.models import CertificateRequest, QuestionDefinition
from apps.masterdata.connector_service import fetch_official_records_for_user
from apps.masterdata.models import CertificateField, FieldDataType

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
        QuestionDefinition.objects.filter(
            certificate_type=req_obj.certificate_type,
            version=req_obj.question_version,
            is_active=True,
        ).order_by("order", "id")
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

    lookup = fetch_official_records_for_user(
        user=viewer,
        register_numbers=[reg_no] if reg_no else [],
        requested_fields=list(mapped_keys),
    )

    connector_available = lookup["available"]
    official_record_status = "UNAVAILABLE"
    official_fields: dict[str, str] = {}

    if not connector_available:
        official_record_status = "UNAVAILABLE"
    elif reg_no and reg_no in lookup.get("duplicates", []):
        official_record_status = "DUPLICATE"
    elif reg_no and reg_no in lookup.get("records", {}):
        rec_info = lookup["records"][reg_no]
        official_record_status = rec_info.get("status", "FOUND")
        official_fields = rec_info.get("fields", {})
    else:
        official_record_status = "NOT_FOUND"

    # Build side-by-side comparison rows
    comparison_rows: list[dict[str, Any]] = []
    missing_items: list[dict[str, str]] = []
    mismatch_count = 0
    match_count = 0

    # Core identity rows first
    core_pairs = [
        ("Register number", "REGISTER_NUMBER", reg_no, FieldDataType.REGISTER_NUMBER),
        ("Student name", "STUDENT_NAME", stu.full_name, FieldDataType.TEXT),
        ("Department", "DEPARTMENT", stu.department, FieldDataType.TEXT),
    ]
    for label, fkey, stu_val, dtype in core_pairs:
        if not connector_available:
            comparison_rows.append(
                {
                    "question": label,
                    "field_key": fkey,
                    "official_value": None,
                    "student_value": stu_val or "",
                    "status": "UNAVAILABLE",
                    "status_label": "Unavailable",
                }
            )
            continue

        field_exists = fkey in fields_by_key or fkey in official_fields
        off_val = official_fields.get(fkey, "")
        if not field_exists:
            status_code = "NOT_IN_DATABASE"
            status_label = "Not in database"
        elif not _clean_text(off_val) and not _clean_text(stu_val):
            status_code = "MISSING_BOTH"
            status_label = "Missing in both"
            missing_items.append({"field": label, "issue": "Missing in both student profile and official database"})
        elif not _clean_text(off_val):
            status_code = "MISSING_IN_DATABASE"
            status_label = "Missing in database"
            missing_items.append({"field": label, "issue": "Missing in official database"})
        elif not _clean_text(stu_val):
            status_code = "MISSING_IN_STUDENT"
            status_label = "Missing in student profile"
            missing_items.append({"field": label, "issue": "Student value is missing"})
        else:
            cmp = compare_values(off_val, stu_val, dtype)
            if cmp == "MATCH":
                status_code = "MATCH"
                status_label = "Match"
                match_count += 1
            else:
                status_code = "MISMATCH"
                status_label = "Mismatch"
                mismatch_count += 1

        comparison_rows.append(
            {
                "question": label,
                "field_key": fkey,
                "official_value": off_val if field_exists else None,
                "student_value": stu_val or "",
                "status": status_code,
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
                    "official_value": None,
                    "student_value": "Not applicable",
                    "status": "NOT_APPLICABLE",
                    "status_label": "Not applicable",
                }
            )
            continue

        if q.is_additional_info:
            additional_info_items.append({"question": q.question_text, "answer": stu_ans})

        if not q.mapped_field_key:
            if q.requires_human_judgment:
                status_code, status_label = "HUMAN_JUDGMENT", "Requires human review"
            elif q.is_additional_info or not _clean_text(stu_ans):
                status_code = "NOT_IN_DATABASE" if _clean_text(stu_ans) else "MISSING_IN_STUDENT"
                status_label = "Not in database" if _clean_text(stu_ans) else "Student did not answer"
                if status_code == "MISSING_IN_STUDENT" and q.is_required:
                    missing_items.append({"field": q.question_text, "issue": "Student did not answer"})
            else:
                status_code, status_label = "NOT_IN_DATABASE", "Not in database"

            comparison_rows.append(
                {
                    "question": q.question_text,
                    "field_key": "",
                    "official_value": None,
                    "student_value": stu_ans,
                    "status": status_code,
                    "status_label": status_label,
                }
            )
            continue

        # Explicitly mapped to an official database field
        fkey = q.mapped_field_key
        fobj = fields_by_key.get(fkey)
        dtype = fobj.data_type if fobj else ("boolean" if q.answer_type == "yes_no" else "text")

        if not connector_available:
            comparison_rows.append(
                {
                    "question": q.question_text,
                    "field_key": fkey,
                    "official_value": None,
                    "student_value": stu_ans,
                    "status": "UNAVAILABLE",
                    "status_label": "Unavailable",
                }
            )
            continue

        field_in_db = fobj is not None and not fobj.is_column_missing
        off_val = official_fields.get(fkey, "") if field_in_db else ""

        if not field_in_db:
            status_code, status_label = "NOT_IN_DATABASE", "Not available in database"
        elif q.requires_human_judgment:
            status_code, status_label = "HUMAN_JUDGMENT", "Requires human review"
        elif _clean_text(off_val) and not _clean_text(stu_ans):
            status_code, status_label = "MISSING_IN_STUDENT", "Missing student answer"
            missing_items.append({"field": q.question_text, "issue": "Official value exists, but student did not answer"})
        elif _clean_text(stu_ans) and not _clean_text(off_val):
            status_code, status_label = "MISSING_IN_DATABASE", "Missing in database"
            missing_items.append({"field": q.question_text, "issue": "Student answered, but official database value is empty"})
        elif not _clean_text(stu_ans) and not _clean_text(off_val):
            status_code, status_label = "MISSING_BOTH", "Missing in both"
            missing_items.append({"field": q.question_text, "issue": "Missing in both sources"})
        else:
            cmp = compare_values(off_val, stu_ans, dtype)
            if cmp == "MATCH":
                status_code, status_label = "MATCH", "Match"
                match_count += 1
            else:
                status_code, status_label = "MISMATCH", "Mismatch"
                mismatch_count += 1

        comparison_rows.append(
            {
                "question": q.question_text,
                "field_key": fkey,
                "official_value": off_val if field_in_db else None,
                "student_value": stu_ans,
                "status": status_code,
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
