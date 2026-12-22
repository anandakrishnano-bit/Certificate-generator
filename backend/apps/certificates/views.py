"""Student, Faculty, and Administrator Certificate Workflow, Template, Question, Event & Generation APIs."""

from __future__ import annotations

import re
import uuid
from datetime import date, datetime
from pathlib import Path

from django.conf import settings
from django.db import IntegrityError, connection, transaction
from django.db.models import Q
from django.db.models.functions import Lower
from django.http import HttpResponse
from django.utils import timezone
from config.exceptions import safe_error_message
from rest_framework import status
from rest_framework.parsers import JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.auth_utils import parse_positive_int, parse_strict_bool
from apps.accounts.crypto_utils import decrypt_envelope, encrypt_envelope
from apps.accounts.models import UserRole
from apps.accounts.permissions import IsActivePortalUser, IsAdminRole, IsFacultyOrAdmin, IsStudentRole, faculty_has_perm
from apps.accounts.storage_backend import private_storage
from apps.audit.services import notify_student, record_audit
from apps.certificates.models import (
    AnswerType,
    BackgroundJob,
    CertificateRequest,
    CertificateTemplate,
    CertificateType,
    Event,
    IssuedCertificate,
    JobStatus,
    QuestionDefinition,
    RequestAttachment,
    RequestStatus,
)
from apps.certificates.pdf_service import (
    PLACEHOLDER_KEY_RE,
    RESERVED_STUDENT_PLACEHOLDER_KEYS,
    generate_certificate_for_request,
    inspect_and_store_template,
    list_available_font_families,
    load_decrypted_certificate_pdf,
    normalize_placeholder_key,
    render_template_preview_png,
)
from apps.certificates.verification_engine import build_verification_report
from apps.masterdata.connector_service import fetch_official_records_for_user, get_connector_config
from apps.masterdata.models import CertificateField, MasterWorkbook, StudentMasterRecord


def _validate_safe_regex_pattern(pattern: str) -> tuple[bool, str]:
    """Validate regex syntax and reject nested/catastrophic backtracking constructs (ReDoS protection)."""
    pat = str(pattern or "")
    if not pat:
        return True, ""
    if len(pat) > 120:
        return False, "Validation regex pattern must be 120 characters or fewer."
    if re.search(r"\\[1-9]", pat) or any(tok in pat for tok in ("(?=", "(?!", "(?<=", "(?<!", "(?(")):
        return False, "Lookarounds and backreferences are not permitted in validation regex patterns."
    try:
        re.compile(pat)
    except re.error:
        return False, "Invalid regular expression syntax in validation rules."

    stack: list[dict[str, bool]] = []
    in_char_class = False
    char_class_start = False
    esc = False
    just_closed_risky_group = False
    prev_was_quant = False
    i = 0
    while i < len(pat):
        ch = pat[i]
        if esc:
            esc = False
            just_closed_risky_group = False
            prev_was_quant = False
            i += 1
            continue
        if ch == "\\":
            esc = True
            just_closed_risky_group = False
            prev_was_quant = False
            i += 1
            continue
        if in_char_class:
            if ch == "]" and not char_class_start:
                in_char_class = False
            else:
                char_class_start = False
            i += 1
            continue
        if ch == "[":
            in_char_class = True
            char_class_start = True
            just_closed_risky_group = False
            prev_was_quant = False
            if i + 1 < len(pat) and pat[i + 1] == "^":
                i += 1
            i += 1
            continue
        if ch == "(":
            stack.append({"has_quant": False, "has_alt": False})
            just_closed_risky_group = False
            prev_was_quant = False
            i += 1
            continue
        if ch == ")":
            if stack:
                frame = stack.pop()
                just_closed_risky_group = bool(frame["has_quant"] or frame["has_alt"])
                if stack:
                    stack[-1]["has_quant"] = stack[-1]["has_quant"] or frame["has_quant"]
            else:
                just_closed_risky_group = False
            prev_was_quant = False
            i += 1
            continue
        if ch == "|":
            if stack:
                stack[-1]["has_alt"] = True
            just_closed_risky_group = False
            prev_was_quant = False
            i += 1
            continue
        quant_match = re.match(r"\{\d+(?:,\d*)?\}", pat[i:]) if ch == "{" else None
        if ch in ("*", "+") or quant_match:
            if prev_was_quant or just_closed_risky_group:
                return False, "Nested or repeating group quantifiers are not allowed in validation regex patterns."
            for frame in stack:
                frame["has_quant"] = True
            if quant_match:
                i += len(quant_match.group(0)) - 1
            prev_was_quant = True
            just_closed_risky_group = False
            i += 1
            continue
        if ch == "?":
            prev_was_quant = True
            just_closed_risky_group = False
            i += 1
            continue
        just_closed_risky_group = False
        prev_was_quant = False
        i += 1
    return True, ""


def _serialize_question(q: QuestionDefinition, *, include_internal: bool = True) -> dict:
    data = {
        "id": str(q.id),
        "order": q.order,
        "version": q.version,
        "question_text": q.question_text,
        "help_text": q.help_text,
        "answer_type": q.answer_type,
        "options_json": q.options_json,
        "is_required": q.is_required,
        "requires_document": q.requires_document,
        "validation_rules_json": q.validation_rules_json,
        "conditional_rule_json": q.conditional_rule_json,
        "is_active": q.is_active,
    }
    if include_internal:
        vmode = "auto_compare"
        if q.requires_human_judgment:
            vmode = "manual_review"
        elif q.is_additional_info:
            vmode = "supplementary"
        data.update(
            {
                "eligibility_rule_json": q.eligibility_rule_json,
                "mapped_field_key": q.mapped_field_key,
                "mapped_workbook_id": str(q.mapped_workbook_id) if q.mapped_workbook_id else None,
                "mapped_workbook_name": q.mapped_workbook.original_filename if q.mapped_workbook else "",
                "mapped_sheet": q.mapped_sheet,
                "mapped_column_name": q.mapped_column_name,
                "template_placeholder_key": q.template_placeholder_key,
                "verification_mode": vmode,
                "requires_human_judgment": q.requires_human_judgment,
                "is_additional_info": q.is_additional_info,
            }
        )
    return data


def _serialize_cert_type(ct: CertificateType) -> dict:
    return {
        "id": str(ct.id),
        "name": ct.name,
        "category": ct.category,
        "description": ct.description,
        "event_id": str(ct.event_id) if ct.event_id else None,
        "event_name": ct.event.name if ct.event else "",
        "template_id": str(ct.template_id) if ct.template_id else None,
        "template_name": ct.template.name if ct.template else "",
        "allowed_departments": ct.allowed_departments,
        "available_from": ct.available_from.isoformat() if ct.available_from else None,
        "available_until": ct.available_until.isoformat() if ct.available_until else None,
        "is_enabled": ct.is_enabled,
        "numbering_config_json": ct.numbering_config_json,
        "require_faculty_approval": ct.require_faculty_approval,
        "require_admin_approval": ct.require_admin_approval,
        "allow_direct_admin_approval": ct.allow_direct_admin_approval,
        "faculty_can_generate": ct.faculty_can_generate,
        "question_version": ct.question_version,
    }


def _append_approval_history(req: CertificateRequest, actor, action: str, status_val: str, reason: str = "") -> None:
    history = list(req.approval_history_json or [])
    history.append(
        {
            "actor_id": str(actor.id),
            "actor_name": actor.full_name or actor.username,
            "actor_role": actor.role,
            "action": action,
            "status": status_val,
            "reason": reason,
            "timestamp": timezone.now().isoformat(),
        }
    )
    req.approval_history_json = history


def _master_map_for_requests(reqs: list[CertificateRequest]) -> dict[str, StudentMasterRecord]:
    regs = [r.student.registration_number for r in reqs if r.student and r.student.registration_number]
    if not regs:
        return {}
    return {
        m.registration_number.casefold(): m
        for m in StudentMasterRecord.objects.filter(registration_number__in=regs)
    }


def _serialize_request(
    req: CertificateRequest,
    include_internal: bool = False,
    master_rec: StudentMasterRecord | None = None,
) -> dict:
    issued = getattr(req, "issued_certificate", None)
    mrec = master_rec
    if mrec is None and req.student and req.student.registration_number:
        mrec = StudentMasterRecord.objects.filter(registration_number__iexact=req.student.registration_number).first()
    stu_name = mrec.full_name if mrec else (req.student.full_name or req.student.username)
    stu_reg = mrec.registration_number if mrec else req.student.registration_number
    stu_dept = mrec.department if mrec else req.student.department

    data = {
        "id": str(req.id),
        "reference_number": req.reference_number,
        "student_id": str(req.student_id),
        "student_name": stu_name,
        "registration_number": stu_reg,
        "department": stu_dept,
        "batch_label": mrec.batch_label if mrec else "",
        "graduation_year": mrec.graduation_year if mrec else None,
        "master_data_sourced": mrec is not None,
        "master_record_archived": bool(mrec.is_archived) if mrec else False,
        "certificate_type_id": str(req.certificate_type_id),
        "certificate_type_name": req.certificate_type.name,
        "status": req.status,
        "status_label": req.get_status_display(),
        "question_version": req.question_version,
        "answers_json": req.answers_json,
        "eligibility_passed": req.eligibility_passed,
        "eligibility_flags": req.eligibility_flags,
        "faculty_comments": req.faculty_comments,
        "rejection_reason": req.rejection_reason,
        "revision_history_json": req.revision_history_json,
        "attachments": [
            {"id": str(a.id), "original_filename": a.original_filename, "size_bytes": a.size_bytes}
            for a in req.attachments.all()
        ],
        "issued_certificate": (
            {
                "id": str(issued.id),
                "certificate_number": issued.certificate_number,
                "issued_at": issued.issued_at.isoformat(),
                "chosen_font_sizes": issued.chosen_font_sizes_json,
                "student_download_enabled": bool(issued.student_download_enabled),
                "download_permission_updated_at": issued.download_permission_updated_at.isoformat() if issued.download_permission_updated_at else None,
                "download_permission_updated_by_name": issued.download_permission_updated_by.full_name if issued.download_permission_updated_by else None,
                "is_revoked": issued.is_revoked,
                "revocation_reason": issued.revocation_reason,
                "revoked_at": issued.revoked_at.isoformat() if issued.revoked_at else None,
            }
            if issued
            else None
        ),
        "certificate_type_workflow": {
            "require_faculty_approval": req.certificate_type.require_faculty_approval,
            "require_admin_approval": req.certificate_type.require_admin_approval,
            "allow_direct_admin_approval": req.certificate_type.allow_direct_admin_approval,
            "faculty_can_generate": req.certificate_type.faculty_can_generate,
        },
        "faculty_decision": req.faculty_decision,
        "faculty_reviewed_at": req.faculty_reviewed_at.isoformat() if req.faculty_reviewed_at else None,
        "admin_decision": req.admin_decision,
        "admin_reviewed_by_name": req.admin_reviewed_by.full_name if req.admin_reviewed_by else None,
        "admin_reviewed_at": req.admin_reviewed_at.isoformat() if req.admin_reviewed_at else None,
        "admin_comments": req.admin_comments,
        "approval_history_json": req.approval_history_json,
        "submitted_at": req.submitted_at.isoformat(),
        "updated_at": req.updated_at.isoformat(),
    }
    if include_internal:
        data["internal_notes"] = req.internal_notes
        data["reviewed_by_name"] = req.reviewed_by.full_name if req.reviewed_by else None
        data["reviewed_at"] = req.reviewed_at.isoformat() if req.reviewed_at else None
        data["mismatch_flagged"] = req.mismatch_flagged
        data["mismatch_flag_reason"] = req.mismatch_flag_reason
    return data


def _evaluate_answers_and_eligibility(cert_type: CertificateType, answers: list[dict]) -> tuple[bool, list[str], bool]:
    """Validate required questions & conditional eligibility rules.

    Returns (eligibility_passed, flags, block_submission).
    """
    if not isinstance(answers, list):
        raise ValueError("Submitted answers must be provided as a list.")
    clean_answers = [a for a in answers if isinstance(a, dict)]
    questions = list(
        QuestionDefinition.objects.filter(
            certificate_type=cert_type, version=cert_type.question_version, is_active=True
        ).order_by("order")
    )
    ans_by_order = {int(a.get("order", 0)): a.get("answer", "") for a in clean_answers if a.get("order") is not None}
    ans_by_qid = {str(a.get("question_id", "")): a.get("answer", "") for a in clean_answers if a.get("question_id")}

    flags: list[str] = []
    eligibility_passed = True
    block = False

    for q in questions:
        cond = q.conditional_rule_json or {}
        if cond.get("depends_on_order"):
            dep_ans = str(ans_by_order.get(int(cond["depends_on_order"]), "")).strip().lower()
            expected = str(cond.get("equals", "")).strip().lower()
            if dep_ans != expected:
                continue  # Conditional question not triggered

        raw_ans = ans_by_qid.get(str(q.id))
        if raw_ans is None or str(raw_ans).strip() == "":
            raw_ans = ans_by_order.get(q.order)
        val = "" if raw_ans is None else str(raw_ans).strip()
        if q.is_required and not val and q.answer_type != "file_upload":
            raise ValueError(f"Question {q.order} is required: '{q.question_text}'.")

        if val:
            rules = q.validation_rules_json or {}
            if q.answer_type == AnswerType.MCQ and q.options_json:
                allowed_opts = [str(o).strip().lower() for o in q.options_json if str(o).strip()]
                if allowed_opts and val.lower() not in allowed_opts:
                    raise ValueError(f"Question {q.order}: answer must be one of {', '.join(q.options_json)}.")
            elif q.answer_type == AnswerType.YES_NO:
                if val.lower() not in ("yes", "no"):
                    raise ValueError(f"Question {q.order}: please answer Yes or No.")
            elif q.answer_type == AnswerType.NUMBER:
                try:
                    num_val = float(val.replace(",", ""))
                except ValueError:
                    raise ValueError(f"Question {q.order}: enter a valid number.")
                if rules.get("min_value") not in (None, "") and num_val < float(rules["min_value"]):
                    raise ValueError(f"Question {q.order}: value must be at least {rules['min_value']}.")
                if rules.get("max_value") not in (None, "") and num_val > float(rules["max_value"]):
                    raise ValueError(f"Question {q.order}: value must be at most {rules['max_value']}.")
            elif q.answer_type == AnswerType.EMAIL:
                if len(val) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", val):
                    raise ValueError(f"Question {q.order}: enter a valid email address.")
            elif q.answer_type == AnswerType.DATE:
                parsed_date = False
                for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y"):
                    try:
                        datetime.strptime(val, fmt)
                        parsed_date = True
                        break
                    except ValueError:
                        continue
                if not parsed_date:
                    raise ValueError(f"Question {q.order}: enter a valid date (YYYY-MM-DD).")

            if rules.get("min_length") not in (None, "") and len(val) < int(rules["min_length"]):
                raise ValueError(f"Question {q.order}: minimum length is {rules['min_length']} characters.")
            if rules.get("max_length") not in (None, "") and len(val) > int(rules["max_length"]):
                raise ValueError(f"Question {q.order}: maximum length is {rules['max_length']} characters.")
            if rules.get("pattern"):
                if len(val) > 500:
                    raise ValueError(f"Question {q.order}: answer is too long for pattern validation (maximum 500 characters).")
                pat_str = str(rules["pattern"])
                pat_ok, _pat_err = _validate_safe_regex_pattern(pat_str)
                if pat_ok:
                    try:
                        if not re.fullmatch(pat_str, val):
                            raise ValueError(f"Question {q.order}: answer format does not match the required pattern.")
                    except re.error:
                        pass

        elig = q.eligibility_rule_json or {}
        if elig.get("expected_answer"):
            if val.lower() != str(elig["expected_answer"]).strip().lower():
                eligibility_passed = False
                msg = f"Question {q.order}: submitted response does not satisfy the eligibility requirement."
                flags.append(msg)
                if elig.get("on_fail") == "block":
                    block = True
    return eligibility_passed, flags, block


# ------------------------------------------------------------------
# STUDENT PORTAL ENDPOINTS
# ------------------------------------------------------------------
class StudentCertificateTypeListView(APIView):
    permission_classes = [IsStudentRole]

    def get(self, request):
        today = date.today()
        mrec = StudentMasterRecord.objects.filter(
            registration_number__iexact=request.user.registration_number, is_archived=False
        ).first()
        if not mrec:
            return Response({"results": [], "master_record_missing": True})
        dept = (mrec.department or "").strip().lower()
        cts = CertificateType.objects.filter(is_enabled=True).select_related("event", "template")
        available = []
        for ct in cts:
            if ct.allowed_departments:
                allowed = [d.strip().lower() for d in ct.allowed_departments]
                if dept not in allowed:
                    continue
            if ct.available_from and today < ct.available_from:
                continue
            if ct.available_until and today > ct.available_until:
                continue
            available.append(_serialize_cert_type(ct))
        return Response({"results": available})


class CertificateTypeQuestionsView(APIView):
    permission_classes = [IsActivePortalUser]

    def get(self, request, type_id):
        ct = CertificateType.objects.filter(id=type_id).first()
        if not ct:
            return Response({"detail": "Certificate type not found."}, status=status.HTTP_404_NOT_FOUND)
        is_staff = request.user.role in (UserRole.ADMIN, UserRole.FACULTY)
        if not is_staff:
            if not ct.is_enabled:
                return Response({"detail": "Certificate type is not available."}, status=status.HTTP_404_NOT_FOUND)
            if ct.allowed_departments:
                mrec = StudentMasterRecord.objects.filter(
                    registration_number__iexact=request.user.registration_number, is_archived=False
                ).first()
                dept = (mrec.department or "").strip().lower() if mrec else ""
                if not mrec or dept not in [str(d).strip().lower() for d in ct.allowed_departments]:
                    return Response({"detail": "This certificate type is not enabled for your department."}, status=status.HTTP_403_FORBIDDEN)
        qs = QuestionDefinition.objects.filter(
            certificate_type=ct, version=ct.question_version, is_active=True
        ).order_by("order")
        return Response(
            {
                "certificate_type": _serialize_cert_type(ct),
                "questions": [_serialize_question(q, include_internal=is_staff) for q in qs],
            }
        )


class StudentRequestListCreateView(APIView):
    permission_classes = [IsStudentRole]

    def get(self, request):
        reqs = list(
            CertificateRequest.objects.filter(student=request.user)
            .select_related("student", "certificate_type", "issued_certificate")
            .prefetch_related("attachments")
        )
        m_map = _master_map_for_requests(reqs)
        return Response({
            "results": [
                _serialize_request(r, master_rec=m_map.get((r.student.registration_number or "").casefold()))
                for r in reqs
            ]
        })

    def post(self, request):
        ct_id = request.data.get("certificate_type_id")
        raw_answers = request.data.get("answers")
        answers = [] if raw_answers is None else raw_answers
        if not isinstance(answers, list):
            return Response({"detail": "Submitted answers must be a list."}, status=status.HTTP_400_BAD_REQUEST)
        mrec = StudentMasterRecord.objects.filter(
            registration_number__iexact=request.user.registration_number, is_archived=False
        ).first()
        if not mrec:
            return Response(
                {"detail": "Your student record is missing or archived in institutional Master Data. Contact Administration."},
                status=status.HTTP_403_FORBIDDEN,
            )
        ct = CertificateType.objects.filter(id=ct_id, is_enabled=True).first()
        if not ct:
            return Response({"detail": "Certificate type is not available."}, status=status.HTTP_400_BAD_REQUEST)

        # Department eligibility check strictly against Master Data
        if ct.allowed_departments:
            if (mrec.department or "").strip().lower() not in [d.lower() for d in ct.allowed_departments]:
                return Response({"detail": "This certificate type is not enabled for your department."}, status=status.HTTP_403_FORBIDDEN)

        submitted_qver = request.data.get("question_version")
        if submitted_qver not in (None, ""):
            try:
                if int(submitted_qver) != ct.question_version:
                    return Response(
                        {
                            "detail": "The application questions for this certificate type were updated. Please review the latest questions below and submit again.",
                            "code": "questions_updated",
                            "question_version": ct.question_version,
                        },
                        status=status.HTTP_409_CONFLICT,
                    )
            except (TypeError, ValueError):
                return Response({"detail": "Invalid question version."}, status=status.HTTP_400_BAD_REQUEST)

        try:
            elig_ok, flags, block = _evaluate_answers_and_eligibility(ct, answers)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        if block:
            return Response(
                {"detail": "Eligibility requirement not satisfied: " + "; ".join(flags)},
                status=status.HTTP_400_BAD_REQUEST,
            )

        active_statuses = [
            RequestStatus.SUBMITTED,
            RequestStatus.UNDER_REVIEW,
            RequestStatus.ADDITIONAL_INFO_REQUIRED,
            RequestStatus.FACULTY_APPROVED,
            RequestStatus.PENDING_ADMIN_APPROVAL,
            RequestStatus.ADMIN_APPROVED,
            RequestStatus.APPROVED,
            RequestStatus.GENERATION_PENDING,
        ]
        idem_key = str(request.headers.get("Idempotency-Key", "") or request.data.get("idempotency_key", "")).strip()
        if idem_key:
            for prev_req in CertificateRequest.objects.filter(student=request.user, certificate_type=ct)[:10]:
                hist = prev_req.revision_history_json or []
                if hist and hist[0].get("idempotency_key") == idem_key:
                    return Response({"request": _serialize_request(prev_req), "idempotent_replay": True}, status=status.HTTP_200_OK)

        with transaction.atomic():
            if CertificateRequest.objects.filter(
                student=request.user, certificate_type=ct, status__in=active_statuses
            ).exists():
                return Response(
                    {"detail": "You already have an active request in progress for this certificate type."},
                    status=status.HTTP_409_CONFLICT,
                )
            ref_no = f"REQ-{date.today().year}-{uuid.uuid4().hex[:8].upper()}"
            req_obj = CertificateRequest.objects.create(
                reference_number=ref_no,
                student=request.user,
                certificate_type=ct,
                status=RequestStatus.SUBMITTED,
                question_version=ct.question_version,
                answers_json=answers,
                eligibility_passed=elig_ok,
                eligibility_flags=flags,
                revision_history_json=[{"action": "submitted", "answers": answers, **({"idempotency_key": idem_key} if idem_key else {})}],
            )
            notify_student(
                request.user,
                "Request Submitted",
                f"Your request {ref_no} for {ct.name} has been submitted for faculty review.",
                request_id=str(req_obj.id),
            )
            record_audit(
                action="student_request_submitted",
                request=request,
                target_type="CertificateRequest",
                target_id=str(req_obj.id),
                details={"reference_number": ref_no, "certificate_type": ct.name},
            )
        return Response({"request": _serialize_request(req_obj)}, status=status.HTTP_201_CREATED)


class StudentRequestResubmitView(APIView):
    permission_classes = [IsStudentRole]

    def post(self, request, request_id):
        answers = request.data.get("answers")
        with transaction.atomic():
            qs = CertificateRequest.objects.select_related("student", "certificate_type").filter(id=request_id)
            if connection.features.has_select_for_update:
                qs = qs.select_for_update()
            req_obj = qs.first()
            if not req_obj or req_obj.student_id != request.user.id:
                return Response({"detail": "Request not found."}, status=status.HTTP_404_NOT_FOUND)
            if req_obj.status != RequestStatus.ADDITIONAL_INFO_REQUIRED:
                return Response({"detail": "Only requests awaiting additional information can be resubmitted."}, status=status.HTTP_400_BAD_REQUEST)

            eff_answers = req_obj.answers_json if answers is None else answers
            try:
                elig_ok, flags, block = _evaluate_answers_and_eligibility(req_obj.certificate_type, eff_answers)
            except ValueError as exc:
                return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
            if block:
                return Response(
                    {"detail": "Eligibility requirement not satisfied: " + "; ".join(flags)},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            req_obj.revision_history_json = [
                *req_obj.revision_history_json,
                {"action": "resubmitted", "previous_answers": req_obj.answers_json, "new_answers": eff_answers},
            ]
            req_obj.answers_json = eff_answers
            req_obj.eligibility_passed = elig_ok
            req_obj.eligibility_flags = flags
            req_obj.status = RequestStatus.SUBMITTED
            req_obj.version = (req_obj.version or 1) + 1
            req_obj.save()
        record_audit(action="student_request_resubmitted", request=request, target_type="CertificateRequest", target_id=str(req_obj.id))
        return Response({"request": _serialize_request(req_obj)})


class StudentAttachmentUploadView(APIView):
    permission_classes = [IsStudentRole]
    parser_classes = [MultiPartParser]

    def post(self, request, request_id):
        req_obj = CertificateRequest.objects.filter(id=request_id).first()
        if not req_obj or req_obj.student_id != request.user.id:
            return Response({"detail": "Request not found."}, status=status.HTTP_404_NOT_FOUND)
        if req_obj.status not in (
            RequestStatus.SUBMITTED,
            RequestStatus.ADDITIONAL_INFO_REQUIRED,
            RequestStatus.UNDER_REVIEW,
        ):
            return Response(
                {"detail": "Attachments can only be uploaded while a request is under review or awaiting additional information."},
                status=status.HTTP_409_CONFLICT,
            )
        f = request.FILES.get("file")
        if not f:
            return Response({"detail": "No file uploaded."}, status=status.HTTP_400_BAD_REQUEST)
        raw = f.read()
        if len(raw) > getattr(settings, "MAX_ATTACHMENT_UPLOAD_BYTES", 5 * 1024 * 1024):
            return Response({"detail": "Attachment exceeds 5 MB limit."}, status=status.HTTP_400_BAD_REQUEST)
        if raw.startswith(b"%PDF-"):
            detected_mime = "application/pdf"
        elif raw.startswith(b"\x89PNG"):
            detected_mime = "image/png"
        elif raw.startswith(b"\xff\xd8\xff"):
            detected_mime = "image/jpeg"
        else:
            return Response({"detail": "Only PDF, PNG, or JPG attachments are permitted."}, status=status.HTTP_400_BAD_REQUEST)

        att_id = uuid.uuid4()
        sname = f"{att_id}.bin.enc"
        enc_blob = encrypt_envelope(raw, aad=f"attachment:{att_id}".encode("utf-8"))
        private_storage.put_bytes(f"attachments/{sname}", enc_blob)
        clean_orig = Path(f.name or "attachment").name[:255] or "attachment"
        att = RequestAttachment.objects.create(
            id=att_id,
            request=req_obj,
            original_filename=clean_orig,
            storage_name=sname,
            content_type=detected_mime,
            size_bytes=len(raw),
        )
        return Response({"id": str(att.id), "original_filename": att.original_filename}, status=status.HTTP_201_CREATED)


class AttachmentDownloadView(APIView):
    """Download student-submitted supporting attachment with strict ownership / faculty RBAC check."""

    permission_classes = [IsActivePortalUser]

    def get(self, request, attachment_id):
        att = RequestAttachment.objects.select_related(
            "request", "request__student", "request__certificate_type"
        ).filter(id=attachment_id).first()
        if not att:
            return Response({"detail": "Attachment not found."}, status=status.HTTP_404_NOT_FOUND)

        if request.user.role == UserRole.STUDENT:
            if att.request.student_id != request.user.id:
                record_audit(action="unauthorized_attachment_download", request=request, target_id=str(attachment_id), success=False)
                return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
        elif request.user.role == UserRole.FACULTY:
            ev_id = str(att.request.certificate_type.event_id) if att.request.certificate_type.event_id else None
            if not faculty_has_perm(
                request.user,
                "can_view_requests",
                cert_type_id=str(att.request.certificate_type_id),
                event_id=ev_id,
                department=att.request.student.department,
            ):
                return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)

        try:
            stored = private_storage.get_bytes(f"attachments/{att.storage_name}")
        except FileNotFoundError:
            return Response({"detail": "Attachment file is missing from storage."}, status=status.HTTP_404_NOT_FOUND)

        raw = (
            decrypt_envelope(stored, expected_aad=f"attachment:{att.id}".encode("utf-8"))
            if att.storage_name.endswith(".enc")
            else stored
        )

        record_audit(action="attachment_downloaded", request=request, target_type="RequestAttachment", target_id=str(att.id))
        resp = HttpResponse(raw, content_type=att.content_type or "application/octet-stream")
        safe_name = re.sub(r'[\r\n;"\\]+', "_", Path(att.original_filename or "attachment").name)[:180] or "attachment"
        resp["Content-Disposition"] = f'attachment; filename="{safe_name}"'
        resp["X-Content-Type-Options"] = "nosniff"
        return resp


class CertificateDownloadView(APIView):
    """Download generated certificate PDF with strict ownership / faculty RBAC check."""

    permission_classes = [IsActivePortalUser]

    def get(self, request, cert_id):
        cert = IssuedCertificate.objects.select_related("student", "certificate_type", "request").filter(id=cert_id).first()
        if not cert:
            return Response({"detail": "Certificate not found."}, status=status.HTTP_404_NOT_FOUND)
        if cert.is_revoked or cert.request.status == RequestStatus.REVOKED:
            return Response({"detail": "This certificate has been revoked and cannot be downloaded."}, status=status.HTTP_403_FORBIDDEN)
        if request.user.role == UserRole.STUDENT and cert.request.status != RequestStatus.ISSUED:
            return Response({"detail": "Certificate is not yet issued."}, status=status.HTTP_403_FORBIDDEN)

        if request.user.role == UserRole.STUDENT:
            if cert.student_id != request.user.id:
                record_audit(
                    action="unauthorized_certificate_download",
                    request=request,
                    target_type="IssuedCertificate",
                    target_id=str(cert_id),
                    success=False,
                )
                return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
            if not cert.student_download_enabled:
                record_audit(
                    action="student_download_blocked_disabled",
                    request=request,
                    target_type="IssuedCertificate",
                    target_id=str(cert.id),
                    success=False,
                    details={"certificate_number": cert.certificate_number},
                )
                return Response(
                    {
                        "detail": "Certificate download is currently disabled by faculty/administration. You will be able to download it once permission is enabled.",
                        "code": "download_disabled",
                        "student_download_enabled": False,
                    },
                    status=status.HTTP_403_FORBIDDEN,
                )
        elif request.user.role == UserRole.FACULTY:
            ev_id = str(cert.certificate_type.event_id) if cert.certificate_type.event_id else None
            if not faculty_has_perm(
                request.user,
                "can_view_requests",
                cert_type_id=str(cert.certificate_type_id),
                event_id=ev_id,
                department=cert.student.department,
            ):
                return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)

        pdf_bytes = load_decrypted_certificate_pdf(cert)
        record_audit(
            action="certificate_downloaded",
            request=request,
            target_type="IssuedCertificate",
            target_id=str(cert.id),
            details={"certificate_number": cert.certificate_number},
        )
        resp = HttpResponse(pdf_bytes, content_type="application/pdf")
        safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", cert.certificate_number).strip("_") or "certificate"
        resp["Content-Disposition"] = f'attachment; filename="{safe_name}.pdf"'
        resp["X-Content-Type-Options"] = "nosniff"
        return resp


class CertificateDownloadPermissionView(APIView):
    """Enable or disable student self-download for a generated certificate (Admin or permitted Faculty)."""

    permission_classes = [IsFacultyOrAdmin]

    def post(self, request, cert_id):
        if "enabled" not in request.data:
            return Response({"detail": "Boolean field 'enabled' is required."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            enabled = parse_strict_bool(request.data["enabled"], "enabled")
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            cert_qs = IssuedCertificate.objects.select_related("student", "certificate_type", "request").filter(id=cert_id)
            if connection.features.has_select_for_update:
                cert_qs = cert_qs.select_for_update()
            cert = cert_qs.first()
            if not cert:
                return Response({"detail": "Issued certificate not found."}, status=status.HTTP_404_NOT_FOUND)
            if cert.is_revoked or cert.request.status == RequestStatus.REVOKED:
                return Response({"detail": "Cannot enable downloads for a revoked certificate."}, status=status.HTTP_400_BAD_REQUEST)

            if request.user.role == UserRole.FACULTY:
                ev_id = str(cert.certificate_type.event_id) if cert.certificate_type.event_id else None
                allowed = faculty_has_perm(
                    request.user, "can_approve", cert_type_id=str(cert.certificate_type_id), event_id=ev_id, department=cert.student.department
                ) or faculty_has_perm(
                    request.user, "can_generate_certificates", cert_type_id=str(cert.certificate_type_id), event_id=ev_id, department=cert.student.department
                )
                if not allowed:
                    record_audit(
                        action="unauthorized_download_permission_change",
                        request=request,
                        target_type="IssuedCertificate",
                        target_id=str(cert.id),
                        success=False,
                    )
                    return Response({"detail": "You do not have permission to change student download access."}, status=status.HTTP_403_FORBIDDEN)

            prev_state = bool(cert.student_download_enabled)
            cert.student_download_enabled = enabled
            cert.download_permission_updated_by = request.user
            cert.download_permission_updated_at = timezone.now()
            cert.save(update_fields=["student_download_enabled", "download_permission_updated_by", "download_permission_updated_at"])

            _append_approval_history(
                cert.request,
                request.user,
                "STUDENT_DOWNLOAD_ENABLED" if enabled else "STUDENT_DOWNLOAD_DISABLED",
                cert.request.status,
                f"Student self-download changed from {'Enabled' if prev_state else 'Disabled'} to {'Enabled' if enabled else 'Disabled'}",
            )
            cert.request.save(update_fields=["approval_history_json", "updated_at"])

        notify_student(
            cert.student,
            "Certificate Download Enabled" if enabled else "Certificate Download Restricted",
            (
                f"Download has been enabled for your certificate {cert.certificate_number}."
                if enabled
                else f"Self-download for certificate {cert.certificate_number} has been temporarily disabled by administration/faculty."
            ),
            str(cert.request_id),
        )
        record_audit(
            action="certificate_download_permission_changed",
            request=request,
            target_type="IssuedCertificate",
            target_id=str(cert.id),
            details={
                "certificate_number": cert.certificate_number,
                "previous": prev_state,
                "student_download_enabled": enabled,
            },
        )
        return Response({"request": _serialize_request(cert.request, include_internal=True)})


# ------------------------------------------------------------------
# FACULTY PORTAL ENDPOINTS (Granular Server-Enforced Permissions)
# ------------------------------------------------------------------
class FacultyDashboardView(APIView):
    permission_classes = [IsFacultyOrAdmin]

    def get(self, request):
        qs = CertificateRequest.objects.all()
        if request.user.role == UserRole.FACULTY:
            fp = getattr(request.user, "faculty_permissions", None)
            if not fp or not fp.can_view_requests:
                qs = qs.none()
            else:
                if fp.allowed_certificate_type_ids:
                    qs = qs.filter(certificate_type_id__in=fp.allowed_certificate_type_ids)
                if fp.allowed_event_ids:
                    qs = qs.filter(certificate_type__event_id__in=fp.allowed_event_ids)
                if fp.allowed_departments:
                    allowed_depts = [str(d).strip().casefold() for d in fp.allowed_departments if str(d).strip()]
                    if allowed_depts:
                        qs = qs.annotate(_dept_lower=Lower("student__department")).filter(_dept_lower__in=allowed_depts)
        return Response(
            {
                "incoming": qs.count(),
                "pending": qs.filter(status__in=[RequestStatus.SUBMITTED, RequestStatus.UNDER_REVIEW]).count(),
                "under_review": qs.filter(status=RequestStatus.UNDER_REVIEW).count(),
                "pending_admin_approval": qs.filter(status=RequestStatus.PENDING_ADMIN_APPROVAL).count(),
                "approved": qs.filter(status__in=[RequestStatus.APPROVED, RequestStatus.ADMIN_APPROVED]).count(),
                "rejected": qs.filter(status=RequestStatus.REJECTED).count(),
                "awaiting_generation": qs.filter(status__in=[RequestStatus.APPROVED, RequestStatus.ADMIN_APPROVED, RequestStatus.GENERATION_PENDING]).count(),
                "issued": qs.filter(status=RequestStatus.ISSUED).count(),
            }
        )


class FacultyRequestListView(APIView):
    permission_classes = [IsFacultyOrAdmin]

    def get(self, request):
        if not faculty_has_perm(request.user, "can_view_requests"):
            return Response({"detail": "You do not have permission to view requests."}, status=status.HTTP_403_FORBIDDEN)
        qs = (
            CertificateRequest.objects.select_related("student", "certificate_type", "issued_certificate", "reviewed_by")
            .prefetch_related("attachments")
            .all()
        )
        if request.user.role == UserRole.FACULTY:
            fp = getattr(request.user, "faculty_permissions", None)
            if fp and fp.allowed_certificate_type_ids:
                qs = qs.filter(certificate_type_id__in=fp.allowed_certificate_type_ids)
            if fp and fp.allowed_event_ids:
                qs = qs.filter(certificate_type__event_id__in=fp.allowed_event_ids)
            if fp and fp.allowed_departments:
                allowed_depts = [str(d).strip().casefold() for d in fp.allowed_departments if str(d).strip()]
                if allowed_depts:
                    qs = qs.annotate(_dept_lower=Lower("student__department")).filter(_dept_lower__in=allowed_depts)
        status_f = request.query_params.get("status", "").strip()
        if status_f:
            qs = qs.filter(status=status_f)
        q = request.query_params.get("q", "").strip()
        if q:
            qs = qs.filter(
                Q(reference_number__icontains=q)
                | Q(student__full_name__icontains=q)
                | Q(student__registration_number__icontains=q)
                | Q(certificate_type__name__icontains=q)
            )
        page = parse_positive_int(request.query_params.get("page"), 1, min_val=1, max_val=10000)
        page_size = parse_positive_int(request.query_params.get("page_size"), 50, min_val=1, max_val=200)
        total = qs.count()
        offset = (page - 1) * page_size
        page_items = list(qs[offset:offset + page_size])
        m_map = _master_map_for_requests(page_items)
        return Response({
            "results": [
                _serialize_request(r, include_internal=True, master_rec=m_map.get((r.student.registration_number or "").casefold()))
                for r in page_items
            ],
            "total": total,
            "page": page,
            "page_size": page_size,
        })


class FacultyRequestDetailView(APIView):
    permission_classes = [IsFacultyOrAdmin]

    def get(self, request, request_id):
        req_obj = (
            CertificateRequest.objects.select_related("student", "certificate_type", "issued_certificate")
            .prefetch_related("attachments")
            .filter(id=request_id)
            .first()
        )
        if not req_obj:
            return Response({"detail": "Request not found."}, status=status.HTTP_404_NOT_FOUND)
        ev_id = str(req_obj.certificate_type.event_id) if req_obj.certificate_type.event_id else None
        if not faculty_has_perm(
            request.user,
            "can_view_requests",
            cert_type_id=str(req_obj.certificate_type_id),
            event_id=ev_id,
            department=req_obj.student.department,
        ):
            return Response({"detail": "Not authorized for this certificate type or department."}, status=status.HTTP_403_FORBIDDEN)

        report = build_verification_report(req_obj, request.user)
        official_fields = report["sections"]["official_database_information"]["fields"]
        permitted_fields = [
            {"key": k, "label": k.replace("_", " ").title(), "value": v}
            for k, v in official_fields.items()
        ]
        data = _serialize_request(req_obj, include_internal=True)
        data["student_master_fields"] = permitted_fields
        data["verification_report"] = report
        record_audit(
            action="faculty_viewed_verification_record",
            request=request,
            target_type="CertificateRequest",
            target_id=str(req_obj.id),
            details={
                "register_number": req_obj.student.registration_number,
                "source": report.get("official_source"),
                "connector_available": report.get("connector_available"),
                "mismatches": report["summary"]["mismatches"],
            },
        )
        return Response({"request": data})

    def patch(self, request, request_id):
        req_obj = CertificateRequest.objects.select_related("student", "certificate_type").filter(id=request_id).first()
        if not req_obj:
            return Response({"detail": "Request not found."}, status=status.HTTP_404_NOT_FOUND)
        ev_id = str(req_obj.certificate_type.event_id) if req_obj.certificate_type.event_id else None
        if not faculty_has_perm(
            request.user,
            "can_edit_student_info",
            cert_type_id=str(req_obj.certificate_type_id),
            event_id=ev_id,
            department=req_obj.student.department,
        ):
            return Response({"detail": "You do not have permission to edit student information."}, status=status.HTTP_403_FORBIDDEN)
        stu = req_obj.student
        correction_fields = {}
        if "full_name" in request.data and str(request.data["full_name"]).strip():
            correction_fields["proposed_full_name"] = str(request.data["full_name"]).strip()
        if "department" in request.data and str(request.data["department"]).strip():
            correction_fields["proposed_department"] = str(request.data["department"]).strip()
        if correction_fields:
            snap = dict(req_obj.verification_snapshot_json or {})
            snap["faculty_correction_request"] = correction_fields
            req_obj.verification_snapshot_json = snap
            req_obj.mismatch_flagged = True
            req_obj.mismatch_flag_reason = (
                f"Faculty correction flagged against Master Data ({correction_fields})"
            )
            req_obj.mismatch_flagged_by = request.user
            req_obj.mismatch_flagged_at = timezone.now()
            req_obj.save(
                update_fields=[
                    "verification_snapshot_json",
                    "mismatch_flagged",
                    "mismatch_flag_reason",
                    "mismatch_flagged_by",
                    "mismatch_flagged_at",
                    "updated_at",
                ]
            )
        record_audit(
            action="faculty_flagged_student_correction",
            request=request,
            target_type="CertificateRequest",
            target_id=str(req_obj.id),
            details={"student_id": str(stu.id), **correction_fields},
        )
        return Response({"request": _serialize_request(req_obj, include_internal=True)})


class FacultyRequestDecisionView(APIView):
    permission_classes = [IsFacultyOrAdmin]

    def post(self, request, request_id):
        decision = str(request.data.get("decision", "")).strip().lower()
        comments = str(request.data.get("comments", "")).strip()
        internal_notes = str(request.data.get("internal_notes", ""))
        expected_version = request.data.get("version")

        faculty_mutable = {
            RequestStatus.SUBMITTED,
            RequestStatus.UNDER_REVIEW,
            RequestStatus.ADDITIONAL_INFO_REQUIRED,
        }

        with transaction.atomic():
            qs = CertificateRequest.objects.select_related("student", "certificate_type").filter(id=request_id)
            if connection.features.has_select_for_update:
                qs = qs.select_for_update()
            req_obj = qs.first()
            if not req_obj:
                return Response({"detail": "Request not found."}, status=status.HTTP_404_NOT_FOUND)

            if expected_version is not None:
                try:
                    exp_ver_int = int(expected_version)
                except (TypeError, ValueError):
                    return Response({"detail": "Invalid version value."}, status=status.HTTP_400_BAD_REQUEST)
                if exp_ver_int != int(req_obj.version or 1):
                    return Response(
                        {"detail": "This request was modified by another reviewer. Refresh and try again."},
                        status=status.HTTP_409_CONFLICT,
                    )

            if req_obj.status not in faculty_mutable:
                return Response(
                    {"detail": f"Cannot perform faculty decision while request is in '{req_obj.status}' state."},
                    status=status.HTTP_409_CONFLICT,
                )

            ct_id = str(req_obj.certificate_type_id)
            ev_id = str(req_obj.certificate_type.event_id) if req_obj.certificate_type.event_id else None
            dept = req_obj.student.department

            if not faculty_has_perm(request.user, "can_view_requests", cert_type_id=ct_id, event_id=ev_id, department=dept):
                return Response({"detail": "Not authorized for this department or certificate type."}, status=status.HTTP_403_FORBIDDEN)

            if internal_notes:
                req_obj.internal_notes = internal_notes

            if decision == "approve":
                if not faculty_has_perm(request.user, "can_approve", cert_type_id=ct_id, event_id=ev_id, department=dept):
                    record_audit(action="unauthorized_approval_attempt", request=request, target_id=str(req_obj.id), success=False)
                    return Response({"detail": "You do not have permission to approve this request."}, status=status.HTTP_403_FORBIDDEN)
                cfg = get_connector_config()
                if cfg.is_enabled and cfg.require_verification_for_approval:
                    report = build_verification_report(req_obj, request.user)
                    if not report.get("connector_available"):
                        return Response(
                            {"detail": "Official record verification is temporarily unavailable. Save a pending review instead of approving."},
                            status=status.HTTP_503_SERVICE_UNAVAILABLE,
                        )
                now = timezone.now()
                if req_obj.certificate_type.require_admin_approval:
                    req_obj.status = RequestStatus.PENDING_ADMIN_APPROVAL
                    msg_title = "Faculty Approved — Pending Administrator Approval"
                    msg_body = f"Your request {req_obj.reference_number} was approved by faculty and is now awaiting administrator approval."
                else:
                    req_obj.status = RequestStatus.APPROVED
                    msg_title = "Request Approved"
                    msg_body = f"Your request {req_obj.reference_number} was approved."
                req_obj.faculty_comments = comments
                req_obj.reviewed_by = request.user
                req_obj.reviewed_at = now
                req_obj.faculty_decision = "APPROVED"
                req_obj.faculty_reviewed_at = now
                req_obj.version = (req_obj.version or 1) + 1
                _append_approval_history(req_obj, request.user, "FACULTY_APPROVED", req_obj.status, comments)
                req_obj.save()
                notify_student(req_obj.student, msg_title, msg_body, str(req_obj.id))
                record_audit(
                    action="request_approved",
                    request=request,
                    target_type="CertificateRequest",
                    target_id=str(req_obj.id),
                    details={"next_status": req_obj.status, "require_admin_approval": req_obj.certificate_type.require_admin_approval},
                )

            elif decision == "reject":
                if not faculty_has_perm(request.user, "can_reject", cert_type_id=ct_id, event_id=ev_id, department=dept):
                    return Response({"detail": "You do not have permission to reject this request."}, status=status.HTTP_403_FORBIDDEN)
                reason = str(request.data.get("rejection_reason", "")).strip() or comments
                if not reason:
                    return Response({"detail": "Rejection reason is required."}, status=status.HTTP_400_BAD_REQUEST)
                now = timezone.now()
                req_obj.status = RequestStatus.REJECTED
                req_obj.rejection_reason = reason
                req_obj.faculty_comments = comments
                req_obj.reviewed_by = request.user
                req_obj.reviewed_at = now
                req_obj.faculty_decision = "REJECTED"
                req_obj.faculty_reviewed_at = now
                req_obj.version = (req_obj.version or 1) + 1
                _append_approval_history(req_obj, request.user, "FACULTY_REJECTED", req_obj.status, reason)
                req_obj.save()
                notify_student(req_obj.student, "Request Rejected", f"Request {req_obj.reference_number} rejected: {reason}", str(req_obj.id))
                record_audit(action="request_rejected", request=request, target_type="CertificateRequest", target_id=str(req_obj.id), details={"reason": reason})

            elif decision == "request_info":
                if not faculty_has_perm(request.user, "can_request_info", cert_type_id=ct_id, event_id=ev_id, department=dept):
                    return Response({"detail": "Permission denied."}, status=status.HTTP_403_FORBIDDEN)
                if not comments:
                    return Response({"detail": "Please specify what additional information is required."}, status=status.HTTP_400_BAD_REQUEST)
                req_obj.status = RequestStatus.ADDITIONAL_INFO_REQUIRED
                req_obj.faculty_comments = comments
                req_obj.reviewed_by = request.user
                req_obj.reviewed_at = timezone.now()
                req_obj.version = (req_obj.version or 1) + 1
                req_obj.save()
                notify_student(req_obj.student, "Additional Information Required", f"Request {req_obj.reference_number}: {comments}", str(req_obj.id))
                record_audit(action="request_info_asked", request=request, target_type="CertificateRequest", target_id=str(req_obj.id))

            elif decision == "flag_mismatch":
                flag_reason = str(request.data.get("flag_reason", "")).strip() or comments or internal_notes
                if not flag_reason:
                    return Response({"detail": "Please specify the database mismatch details."}, status=status.HTTP_400_BAD_REQUEST)
                req_obj.mismatch_flagged = True
                req_obj.mismatch_flag_reason = flag_reason
                req_obj.mismatch_flagged_by = request.user
                req_obj.mismatch_flagged_at = timezone.now()
                req_obj.save()
                record_audit(
                    action="request_mismatch_flagged",
                    request=request,
                    target_type="CertificateRequest",
                    target_id=str(req_obj.id),
                    details={"reason": flag_reason},
                )

            elif decision in ("under_review", "save_remarks"):
                if decision == "under_review" or req_obj.status in (RequestStatus.SUBMITTED, RequestStatus.ADDITIONAL_INFO_REQUIRED):
                    req_obj.status = RequestStatus.UNDER_REVIEW
                now = timezone.now()
                req_obj.faculty_comments = comments
                req_obj.reviewed_by = request.user
                req_obj.reviewed_at = now
                if decision == "under_review":
                    req_obj.faculty_decision = "UNDER_REVIEW"
                    req_obj.faculty_reviewed_at = now
                    req_obj.version = (req_obj.version or 1) + 1
                    _append_approval_history(req_obj, request.user, "FACULTY_MARKED_UNDER_REVIEW", req_obj.status, comments or "Marked under review")
                    notify_student(
                        req_obj.student,
                        "Application Under Review",
                        f"Your request {req_obj.reference_number} is currently under review by faculty.",
                        str(req_obj.id),
                    )
                req_obj.save()
                record_audit(
                    action="request_marked_under_review" if decision == "under_review" else "request_pending_review_saved",
                    request=request,
                    target_type="CertificateRequest",
                    target_id=str(req_obj.id),
                    details={"status": req_obj.status},
                )
            else:
                return Response({"detail": "Invalid decision."}, status=status.HTTP_400_BAD_REQUEST)

        return Response({"request": _serialize_request(req_obj, include_internal=True)})


class FacultyGenerateCertificateView(APIView):
    permission_classes = [IsFacultyOrAdmin]

    def post(self, request, request_id):
        req_obj = CertificateRequest.objects.select_related("student", "certificate_type").filter(id=request_id).first()
        if not req_obj:
            return Response({"detail": "Request not found."}, status=status.HTTP_404_NOT_FOUND)
        if request.user.role == UserRole.FACULTY:
            ev_id = str(req_obj.certificate_type.event_id) if req_obj.certificate_type.event_id else None
            if not faculty_has_perm(
                request.user,
                "can_generate_certificates",
                cert_type_id=str(req_obj.certificate_type_id),
                event_id=ev_id,
                department=req_obj.student.department,
            ):
                return Response({"detail": "You do not have permission to generate certificates."}, status=status.HTTP_403_FORBIDDEN)
            if not req_obj.certificate_type.faculty_can_generate:
                return Response({"detail": "Administrator has restricted certificate generation for this certificate type."}, status=status.HTTP_403_FORBIDDEN)

        if req_obj.certificate_type.require_admin_approval and req_obj.status not in (
            RequestStatus.ADMIN_APPROVED, RequestStatus.GENERATION_PENDING
        ):
            return Response(
                {"detail": "Administrator approval is required before this certificate can be generated."},
                status=status.HTTP_403_FORBIDDEN,
            )

        existing = getattr(req_obj, "issued_certificate", None)
        if existing and not existing.is_revoked:
            return Response(
                {"detail": "Certificate has already been issued. Duplicate generation is blocked."},
                status=status.HTTP_409_CONFLICT,
            )

        if req_obj.status not in (
            RequestStatus.APPROVED,
            RequestStatus.ADMIN_APPROVED,
            RequestStatus.GENERATION_PENDING,
        ):
            return Response({"detail": "Only approved requests can be generated."}, status=status.HTTP_400_BAD_REQUEST)

        try:
            issued = generate_certificate_for_request(req_obj, request.user)
        except Exception as exc:
            return Response(
                {"detail": safe_error_message(exc, "Certificate generation could not be completed. Verify template and student record fields.")},
                status=status.HTTP_400_BAD_REQUEST,
            )

        notify_student(
            req_obj.student,
            "Certificate Issued",
            f"Your certificate ({issued.certificate_number}) for {req_obj.certificate_type.name} has been generated. Self-download stays disabled until enabled by faculty or administration.",
            str(req_obj.id),
        )
        record_audit(
            action="certificate_generated",
            request=request,
            target_type="IssuedCertificate",
            target_id=str(issued.id),
            details={"certificate_number": issued.certificate_number, "request_id": str(req_obj.id)},
        )
        return Response({"request": _serialize_request(req_obj, include_internal=True)})


class FacultyBatchGenerateView(APIView):
    permission_classes = [IsFacultyOrAdmin]

    def post(self, request):
        ids = request.data.get("request_ids") or []
        if not isinstance(ids, list) or not ids:
            return Response({"detail": "Provide a non-empty list of request IDs."}, status=status.HTTP_400_BAD_REQUEST)
        if len(ids) > 500:
            return Response({"detail": "Batch generation supports at most 500 requests at a time."}, status=status.HTTP_400_BAD_REQUEST)
        qs = CertificateRequest.objects.select_related("student", "certificate_type").filter(
            id__in=ids, status__in=[RequestStatus.APPROVED, RequestStatus.ADMIN_APPROVED, RequestStatus.GENERATION_PENDING]
        )
        succeeded, failed = [], []
        for req_obj in qs:
            if request.user.role == UserRole.FACULTY:
                ev_id = str(req_obj.certificate_type.event_id) if req_obj.certificate_type.event_id else None
                if (
                    not faculty_has_perm(
                        request.user,
                        "can_generate_certificates",
                        cert_type_id=str(req_obj.certificate_type_id),
                        event_id=ev_id,
                        department=req_obj.student.department,
                    )
                    or not req_obj.certificate_type.faculty_can_generate
                ):
                    failed.append({"id": str(req_obj.id), "error": "Permission denied"})
                    continue
            if req_obj.certificate_type.require_admin_approval and req_obj.status not in (RequestStatus.ADMIN_APPROVED, RequestStatus.GENERATION_PENDING):
                failed.append({"id": str(req_obj.id), "error": "Administrator approval required"})
                continue
            if getattr(req_obj, "issued_certificate", None) and not req_obj.issued_certificate.is_revoked:
                failed.append({"id": str(req_obj.id), "error": "Already issued"})
                continue
            try:
                issued = generate_certificate_for_request(req_obj, request.user)
                notify_student(
                    req_obj.student,
                    "Certificate Issued",
                    f"Certificate {issued.certificate_number} has been generated. Self-download stays disabled until enabled by faculty or administration.",
                    str(req_obj.id),
                )
                succeeded.append({"id": str(req_obj.id), "certificate_number": issued.certificate_number})
            except Exception as exc:
                failed.append(
                    {
                        "id": str(req_obj.id),
                        "error": safe_error_message(exc, "Certificate generation failed validation."),
                    }
                )
        record_audit(action="certificates_batch_generated", request=request, details={"succeeded": len(succeeded), "failed": len(failed)})
        return Response({"succeeded": succeeded, "failed": failed})


# ------------------------------------------------------------------
# ADMIN & PERMITTED FACULTY CONFIGURATION ENDPOINTS
# ------------------------------------------------------------------
class AdminDashboardView(APIView):
    permission_classes = [IsAdminRole]

    def get(self, request):
        from apps.accounts.models import User
        from apps.audit.models import AuditLog

        recent = AuditLog.objects.all()[:15]
        return Response(
            {
                "total_students": User.objects.filter(role=UserRole.STUDENT).count(),
                "active_master_records": StudentMasterRecord.objects.filter(is_archived=False).count(),
                "archived_master_records": StudentMasterRecord.objects.filter(is_archived=True).count(),
                "total_faculty": User.objects.filter(role=UserRole.FACULTY).count(),
                "active_certificate_types": CertificateType.objects.filter(is_enabled=True).count(),
                "pending_requests": CertificateRequest.objects.filter(status__in=[RequestStatus.SUBMITTED, RequestStatus.UNDER_REVIEW]).count(),
                "pending_admin_approval": CertificateRequest.objects.filter(status=RequestStatus.PENDING_ADMIN_APPROVAL).count(),
                "approved_requests": CertificateRequest.objects.filter(status__in=[RequestStatus.APPROVED, RequestStatus.ADMIN_APPROVED]).count(),
                "rejected_requests": CertificateRequest.objects.filter(status=RequestStatus.REJECTED).count(),
                "certificates_issued": IssuedCertificate.objects.count(),
                "recent_activity": [
                    {
                        "id": str(a.id),
                        "timestamp": a.timestamp.isoformat(),
                        "actor": a.actor_identifier,
                        "role": a.actor_role,
                        "action": a.action,
                        "success": a.success,
                    }
                    for a in recent
                ],
            }
        )


class EventListCreateView(APIView):
    permission_classes = [IsFacultyOrAdmin]

    def get(self, request):
        events = Event.objects.all()
        return Response(
            {
                "results": [
                    {
                        "id": str(e.id),
                        "name": e.name,
                        "department": e.department,
                        "start_date": e.start_date.isoformat() if e.start_date else None,
                        "end_date": e.end_date.isoformat() if e.end_date else None,
                        "is_active": e.is_active,
                    }
                    for e in events
                ]
            }
        )

    def post(self, request):
        if request.user.role != UserRole.ADMIN:
            return Response({"detail": "Admin permission required."}, status=status.HTTP_403_FORBIDDEN)
        name = str(request.data.get("name", "")).strip()
        if not name:
            return Response({"detail": "Event name is required."}, status=status.HTTP_400_BAD_REQUEST)
        ev = Event.objects.create(
            name=name,
            department=str(request.data.get("department", "")).strip(),
            start_date=request.data.get("start_date") or None,
            end_date=request.data.get("end_date") or None,
        )
        record_audit(action="event_created", request=request, target_type="Event", target_id=str(ev.id), details={"name": ev.name})
        return Response({"id": str(ev.id), "name": ev.name, "department": ev.department}, status=status.HTTP_201_CREATED)


class CertificateTypeListCreateView(APIView):
    permission_classes = [IsFacultyOrAdmin]

    def get(self, request):
        cts = CertificateType.objects.select_related("event", "template").all()
        return Response({"results": [_serialize_cert_type(ct) for ct in cts]})

    def post(self, request):
        from apps.masterdata.lifecycle_service import get_portal_configuration

        if request.user.role != UserRole.ADMIN:
            return Response({"detail": "Admin permission required."}, status=status.HTTP_403_FORBIDDEN)
        name = str(request.data.get("name", "")).strip()
        if not name:
            return Response({"detail": "Certificate type name is required."}, status=status.HTTP_400_BAD_REQUEST)
        portal_cfg = get_portal_configuration()
        default_num = {
            "prefix": portal_cfg.institution_code or "INST",
            "department_code": portal_cfg.default_department_code or "GEN",
            "event_code": name.split()[0],
            "year": str(date.today().year),
            "starting_number": 1,
            "digits": 3,
            "format_pattern": portal_cfg.default_numbering_pattern or "{prefix}/{department}/{event_code}/{year} {serial}",
            "spaced_digits": False,
            "underline_serial": True,
        }
        ct = CertificateType.objects.create(
            name=name,
            category=str(request.data.get("category", "Participation")).strip(),
            description=str(request.data.get("description", "")).strip(),
            event_id=request.data.get("event_id") or None,
            template_id=request.data.get("template_id") or None,
            allowed_departments=request.data.get("allowed_departments") or [],
            require_faculty_approval=bool(request.data.get("require_faculty_approval", True)),
            require_admin_approval=bool(request.data.get("require_admin_approval", False)),
            allow_direct_admin_approval=bool(request.data.get("allow_direct_admin_approval", True)),
            faculty_can_generate=bool(request.data.get("faculty_can_generate", True)),
            numbering_config_json=request.data.get("numbering_config_json") or default_num,
        )
        record_audit(action="certificate_type_created", request=request, target_type="CertificateType", target_id=str(ct.id), details={"name": ct.name})
        return Response({"certificate_type": _serialize_cert_type(ct)}, status=status.HTTP_201_CREATED)


class CertificateTypeDetailView(APIView):
    permission_classes = [IsAdminRole]

    def patch(self, request, type_id):
        ct = CertificateType.objects.filter(id=type_id).first()
        if not ct:
            return Response({"detail": "Certificate type not found."}, status=status.HTTP_404_NOT_FOUND)
        for attr in (
            "name",
            "category",
            "description",
            "is_enabled",
            "allowed_departments",
            "numbering_config_json",
            "event_id",
            "template_id",
            "require_faculty_approval",
            "require_admin_approval",
            "allow_direct_admin_approval",
            "faculty_can_generate",
        ):
            if attr in request.data:
                setattr(ct, attr, request.data[attr])
        ct.save()
        record_audit(action="certificate_type_updated", request=request, target_type="CertificateType", target_id=str(ct.id))
        return Response({"certificate_type": _serialize_cert_type(ct)})


class QuestionManageView(APIView):
    permission_classes = [IsFacultyOrAdmin]

    def post(self, request, type_id):
        if request.user.role != UserRole.ADMIN and not faculty_has_perm(request.user, "can_manage_questions", cert_type_id=str(type_id)):
            return Response({"detail": "Permission denied."}, status=status.HTTP_403_FORBIDDEN)
        ct = CertificateType.objects.filter(id=type_id).first()
        if not ct:
            return Response({"detail": "Certificate type not found."}, status=status.HTTP_404_NOT_FOUND)
        questions_payload = request.data.get("questions") or []
        valid_answer_types = {c[0] for c in AnswerType.choices}
        new_version = ct.question_version + 1
        seen_tpl_placeholders: set[str] = set()
        created = []
        with transaction.atomic():
            for idx, q in enumerate(questions_payload, start=1):
                q_text = str(q.get("question_text", "")).strip()
                if not q_text:
                    return Response({"detail": f"Question {idx}: question text is required."}, status=status.HTTP_400_BAD_REQUEST)
                ans_type = str(q.get("answer_type", AnswerType.YES_NO)).strip().lower()
                if ans_type not in valid_answer_types:
                    return Response({"detail": f"Question {idx}: unsupported answer format '{ans_type}'."}, status=status.HTTP_400_BAD_REQUEST)

                options = [str(o).strip() for o in (q.get("options_json") or []) if str(o).strip()]
                if ans_type == AnswerType.MCQ and not options:
                    return Response({"detail": f"Question {idx} ('{q_text}'): add at least one option for Multiple Choice questions."}, status=status.HTTP_400_BAD_REQUEST)

                vmode = str(q.get("verification_mode", "")).strip().lower()
                if vmode == "manual_review":
                    req_human, is_add = True, False
                elif vmode == "supplementary":
                    req_human, is_add = False, True
                elif vmode == "auto_compare":
                    req_human, is_add = False, False
                else:
                    req_human = bool(q.get("requires_human_judgment", False))
                    is_add = bool(q.get("is_additional_info", False))

                mapped_wb = None
                wb_id = q.get("mapped_workbook_id") or None
                if wb_id:
                    mapped_wb = MasterWorkbook.objects.filter(id=wb_id, is_deleted=False).first()
                    if mapped_wb is None:
                        return Response(
                            {"detail": f"Question {idx}: selected Master Dataset does not exist or has been deleted."},
                            status=status.HTTP_400_BAD_REQUEST,
                        )
                mapped_col = str(q.get("mapped_column_name", "")).strip()
                mapped_sheet = str(q.get("mapped_sheet", "")).strip() or (mapped_wb.selected_sheet if mapped_wb else "")
                mapped_fkey = str(q.get("mapped_field_key", "")).strip().upper()
                if mapped_wb and mapped_col:
                    # Validate mapped column belongs to selected workbook headers (handling duplicate suffixes)
                    avail_cols = set(mapped_wb.detected_headers or [])
                    if avail_cols and mapped_col not in avail_cols:
                        return Response(
                            {"detail": f"Question {idx}: column '{mapped_col}' does not exist in dataset '{mapped_wb.original_filename}'."},
                            status=status.HTTP_400_BAD_REQUEST,
                        )
                    if not mapped_fkey:
                        f_match = (
                            CertificateField.objects.filter(source_workbook=mapped_wb, source_column__iexact=mapped_col).first()
                            or CertificateField.objects.filter(source_column__iexact=mapped_col).first()
                        )
                        if f_match:
                            mapped_fkey = f_match.key
                elif mapped_fkey and not mapped_col:
                    f_obj = CertificateField.objects.filter(key=mapped_fkey).first()
                    if f_obj:
                        mapped_col = f_obj.source_column or f_obj.label
                        if f_obj.source_workbook and not f_obj.source_workbook.is_deleted:
                            mapped_wb = f_obj.source_workbook
                            mapped_sheet = f_obj.source_sheet

                val_rules = q.get("validation_rules_json") if isinstance(q.get("validation_rules_json"), dict) else {}
                if val_rules.get("pattern"):
                    pat_ok, pat_err = _validate_safe_regex_pattern(str(val_rules["pattern"]))
                    if not pat_ok:
                        return Response(
                            {"detail": f"Question {idx}: {pat_err}"},
                            status=status.HTTP_400_BAD_REQUEST,
                        )
                raw_tpl_key = str(q.get("template_placeholder_key", "") or "").strip()
                tpl_placeholder_key = normalize_placeholder_key(raw_tpl_key) if raw_tpl_key else ""
                if raw_tpl_key and not PLACEHOLDER_KEY_RE.fullmatch(tpl_placeholder_key):
                    return Response(
                        {
                            "detail": (
                                f"Question {idx}: custom template placeholder '{raw_tpl_key}' must start with a letter "
                                "and use 2-80 letters, digits, or underscores."
                            )
                        },
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                if tpl_placeholder_key in RESERVED_STUDENT_PLACEHOLDER_KEYS:
                    return Response(
                        {
                            "detail": (
                                f"Question {idx}: placeholder '{tpl_placeholder_key}' is reserved for official "
                                "institutional records and cannot be filled directly from student answers."
                            )
                        },
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                if tpl_placeholder_key:
                    if tpl_placeholder_key in seen_tpl_placeholders:
                        return Response(
                            {
                                "detail": (
                                    f"Question {idx}: placeholder '{tpl_placeholder_key}' is already assigned to another question."
                                )
                            },
                            status=status.HTTP_400_BAD_REQUEST,
                        )
                    seen_tpl_placeholders.add(tpl_placeholder_key)
                qobj = QuestionDefinition.objects.create(
                    certificate_type=ct,
                    version=new_version,
                    order=int(q.get("order", idx)),
                    question_text=q_text,
                    help_text=str(q.get("help_text", "")).strip(),
                    answer_type=ans_type,
                    options_json=options,
                    is_required=bool(q.get("is_required", True)),
                    requires_document=bool(q.get("requires_document", False) or ans_type == AnswerType.FILE_UPLOAD),
                    validation_rules_json=val_rules,
                    conditional_rule_json=q.get("conditional_rule_json") or {},
                    eligibility_rule_json=q.get("eligibility_rule_json") or {},
                    mapped_field_key=mapped_fkey,
                    mapped_workbook=mapped_wb,
                    mapped_sheet=mapped_sheet,
                    mapped_column_name=mapped_col,
                    template_placeholder_key=tpl_placeholder_key,
                    requires_human_judgment=req_human,
                    is_additional_info=is_add,
                    is_active=True,
                )
                created.append(_serialize_question(qobj))
            ct.question_version = new_version
            ct.save(update_fields=["question_version"])
        record_audit(
            action="questions_updated",
            request=request,
            target_type="CertificateType",
            target_id=str(ct.id),
            details={"version": new_version, "question_count": len(created)},
        )
        return Response({"question_version": new_version, "questions": created})


class TemplateUploadListView(APIView):
    permission_classes = [IsFacultyOrAdmin]
    parser_classes = [MultiPartParser]

    def get(self, request):
        tpls = CertificateTemplate.objects.all()
        fonts = list_available_font_families()
        return Response(
            {
                "available_fonts": fonts,
                "results": [
                    {
                        "id": str(t.id),
                        "name": t.name,
                        "original_filename": t.original_filename,
                        "page_count": t.page_count,
                        "page_width_pt": t.page_width_pt,
                        "page_height_pt": t.page_height_pt,
                        "is_outlined_or_image": t.is_outlined_or_image,
                        "detection_warnings": t.detection_warnings,
                        "placeholders_json": t.placeholders_json,
                        "file_available": private_storage.exists(f"templates/{t.storage_name}"),
                        "created_at": t.created_at.isoformat(),
                    }
                    for t in tpls
                ],
            }
        )

    def post(self, request):
        if request.user.role != UserRole.ADMIN and not faculty_has_perm(request.user, "can_manage_templates"):
            return Response({"detail": "Permission denied."}, status=status.HTTP_403_FORBIDDEN)
        upload = request.FILES.get("file")
        if not upload:
            return Response({"detail": "No PDF template uploaded."}, status=status.HTTP_400_BAD_REQUEST)
        name = str(request.data.get("name") or Path(upload.name).stem).strip()
        try:
            tpl = inspect_and_store_template(upload.read(), upload.name, name, request.user)
        except Exception as exc:
            return Response(
                {"detail": safe_error_message(exc, "Unable to process uploaded PDF template. Please upload a valid PDF file.")},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # If an existing template with the same name/filename had a missing file (e.g. after ephemeral restart),
        # restore the file onto that existing template so linked CertificateTypes continue working automatically.
        orphaned = [
            t
            for t in CertificateTemplate.objects.exclude(id=tpl.id).filter(
                Q(name__iexact=name) | Q(original_filename__iexact=upload.name)
            )
            if not private_storage.exists(f"templates/{t.storage_name}")
        ]
        if orphaned:
            target = orphaned[0]
            target.original_filename = tpl.original_filename
            target.storage_name = tpl.storage_name
            target.page_count = tpl.page_count
            target.page_width_pt = tpl.page_width_pt
            target.page_height_pt = tpl.page_height_pt
            target.is_outlined_or_image = tpl.is_outlined_or_image
            target.detection_warnings = tpl.detection_warnings
            if not target.placeholders_json:
                target.placeholders_json = tpl.placeholders_json
            target.save()
            tpl.delete()
            tpl = target
            record_audit(action="template_restored_on_upload", request=request, target_type="CertificateTemplate", target_id=str(tpl.id))
        else:
            record_audit(action="template_uploaded", request=request, target_type="CertificateTemplate", target_id=str(tpl.id), details={"name": tpl.name, "placeholders": len(tpl.placeholders_json)})
        return Response(
            {
                "available_fonts": list_available_font_families(),
                "template": {
                    "id": str(tpl.id),
                    "name": tpl.name,
                    "original_filename": tpl.original_filename,
                    "page_count": tpl.page_count,
                    "page_width_pt": tpl.page_width_pt,
                    "page_height_pt": tpl.page_height_pt,
                    "is_outlined_or_image": tpl.is_outlined_or_image,
                    "detection_warnings": tpl.detection_warnings,
                    "placeholders_json": tpl.placeholders_json,
                },
            },
            status=status.HTTP_201_CREATED,
        )


class TemplateDetailView(APIView):
    permission_classes = [IsFacultyOrAdmin]
    parser_classes = [JSONParser, MultiPartParser]

    def patch(self, request, template_id):
        if request.user.role != UserRole.ADMIN and not faculty_has_perm(request.user, "can_manage_templates"):
            return Response({"detail": "Permission denied."}, status=status.HTTP_403_FORBIDDEN)
        tpl = CertificateTemplate.objects.filter(id=template_id).first()
        if not tpl:
            return Response({"detail": "Template not found."}, status=status.HTTP_404_NOT_FOUND)
        if "name" in request.data:
            tpl.name = str(request.data["name"]).strip()
        if "placeholders_json" in request.data:
            tpl.placeholders_json = request.data["placeholders_json"]
        tpl.save()
        record_audit(action="template_updated", request=request, target_type="CertificateTemplate", target_id=str(tpl.id))
        return Response({"id": str(tpl.id), "placeholders_json": tpl.placeholders_json})

    def post(self, request, template_id):
        """Re-upload/replace the PDF file for an existing template without breaking linked CertificateTypes."""
        if request.user.role != UserRole.ADMIN and not faculty_has_perm(request.user, "can_manage_templates"):
            return Response({"detail": "Permission denied."}, status=status.HTTP_403_FORBIDDEN)
        tpl = CertificateTemplate.objects.filter(id=template_id).first()
        if not tpl:
            return Response({"detail": "Template not found."}, status=status.HTTP_404_NOT_FOUND)
        upload = request.FILES.get("file")
        if not upload:
            return Response({"detail": "No PDF file provided."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            new_tpl = inspect_and_store_template(upload.read(), upload.name, tpl.name, request.user)
        except Exception as exc:
            return Response(
                {"detail": safe_error_message(exc, "Unable to process uploaded PDF file. Please check the file and try again.")},
                status=status.HTTP_400_BAD_REQUEST,
            )
        old_storage_name = tpl.storage_name
        tpl.original_filename = new_tpl.original_filename
        tpl.storage_name = new_tpl.storage_name
        tpl.page_count = new_tpl.page_count
        tpl.page_width_pt = new_tpl.page_width_pt
        tpl.page_height_pt = new_tpl.page_height_pt
        tpl.is_outlined_or_image = new_tpl.is_outlined_or_image
        tpl.detection_warnings = new_tpl.detection_warnings
        if not tpl.placeholders_json:
            tpl.placeholders_json = new_tpl.placeholders_json
        tpl.save()
        new_tpl.delete()
        if old_storage_name and old_storage_name != tpl.storage_name:
            try:
                private_storage.delete_bytes(f"templates/{old_storage_name}")
            except Exception:
                BackgroundJob.objects.create(
                    job_type="STORAGE_DELETE",
                    status=JobStatus.QUEUED,
                    total_items=1,
                    max_attempts=5,
                    payload_json={"relative_path": f"templates/{old_storage_name}", "source": "CertificateTemplateReplace"},
                    created_by=request.user,
                )
        record_audit(action="template_replaced", request=request, target_type="CertificateTemplate", target_id=str(tpl.id))
        return Response(
            {
                "id": str(tpl.id),
                "file_available": True,
                "page_width_pt": tpl.page_width_pt,
                "page_height_pt": tpl.page_height_pt,
                "placeholders_json": tpl.placeholders_json,
            }
        )

    def delete(self, request, template_id):
        if request.user.role != UserRole.ADMIN and not faculty_has_perm(request.user, "can_manage_templates"):
            return Response({"detail": "Permission denied."}, status=status.HTTP_403_FORBIDDEN)
        tpl = CertificateTemplate.objects.filter(id=template_id).first()
        if not tpl:
            return Response({"detail": "Template not found."}, status=status.HTTP_404_NOT_FOUND)
        name = tpl.name
        old_storage_name = tpl.storage_name
        tpl.delete()
        if old_storage_name:
            try:
                private_storage.delete_bytes(f"templates/{old_storage_name}")
            except Exception:
                BackgroundJob.objects.create(
                    job_type="STORAGE_DELETE",
                    status=JobStatus.QUEUED,
                    total_items=1,
                    max_attempts=5,
                    payload_json={"relative_path": f"templates/{old_storage_name}", "source": "CertificateTemplateDelete"},
                    created_by=request.user,
                )
        record_audit(action="template_deleted", request=request, target_type="CertificateTemplate", target_id=str(template_id), details={"name": name})
        return Response({"detail": "Template deleted."})


class TemplatePreviewView(APIView):
    """Render a live preview PNG using the exact same PDF redaction & font-fitting engine."""

    permission_classes = [IsFacultyOrAdmin]

    def post(self, request, template_id):
        if request.user.role != UserRole.ADMIN and not faculty_has_perm(request.user, "can_manage_templates"):
            return Response({"detail": "Permission denied."}, status=status.HTTP_403_FORBIDDEN)
        tpl = CertificateTemplate.objects.filter(id=template_id).first()
        if not tpl:
            return Response({"detail": "Template not found."}, status=status.HTTP_404_NOT_FOUND)

        # Allow previewing unsaved placeholder adjustments cleanly
        placeholders_override = request.data.get("placeholders_json")
        if isinstance(placeholders_override, list):
            tpl.placeholders_json = placeholders_override

        from apps.masterdata.lifecycle_service import get_portal_configuration

        values_by_key = {str(k).upper(): str(v) for k, v in (request.data.get("values") or {}).items()}
        numbering_cfg = request.data.get("numbering_config_json") or {}
        portal_cfg = get_portal_configuration()
        default_prefix = f"{portal_cfg.institution_code or 'INST'}/{portal_cfg.default_department_code or 'GEN'}/{date.today().year} "
        prefix_part = str(request.data.get("prefix_part", default_prefix))
        raw_serial = str(request.data.get("raw_serial", "001"))
        if "CERTIFICATE_NUMBER" not in values_by_key:
            values_by_key["CERTIFICATE_NUMBER"] = f"{prefix_part}{raw_serial}"

        try:
            preview = render_template_preview_png(
                template=tpl,
                values_by_key=values_by_key,
                numbering_config=numbering_cfg,
                prefix_part=prefix_part,
                raw_serial=raw_serial,
            )
        except FileNotFoundError:
            return Response(
                {"detail": "Template PDF file is missing from server storage. Please re-upload the PDF template."},
                status=status.HTTP_404_NOT_FOUND,
            )
        preview["page_width_pt"] = tpl.page_width_pt
        preview["page_height_pt"] = tpl.page_height_pt
        preview["available_fonts"] = list_available_font_families()
        return Response(preview)


class FacultyBatchGenerateJobView(APIView):
    """Queue non-blocking server-side batch certificate generation."""

    permission_classes = [IsFacultyOrAdmin]

    def post(self, request):
        from apps.certificates.jobs import enqueue_batch_generation

        if request.user.role == UserRole.FACULTY and not faculty_has_perm(request.user, "can_generate_certificates"):
            return Response({"detail": "You do not have permission to generate certificates."}, status=status.HTTP_403_FORBIDDEN)
        ids = request.data.get("request_ids") or []
        if not isinstance(ids, list) or not ids:
            return Response({"detail": "No requests selected."}, status=status.HTTP_400_BAD_REQUEST)
        if len(ids) > 500:
            return Response({"detail": "Batch generation job accepts at most 500 requests at a time."}, status=status.HTTP_400_BAD_REQUEST)
        idem_key = str(request.headers.get("Idempotency-Key", "") or request.data.get("idempotency_key", "")).strip() or None
        job = enqueue_batch_generation(actor_id=request.user.id, request_ids=ids, idempotency_key=idem_key)
        return Response(
            {"job_id": str(job.id), "status": job.status, "total_items": job.total_items},
            status=status.HTTP_202_ACCEPTED,
        )


class BackgroundJobStatusView(APIView):
    permission_classes = [IsFacultyOrAdmin]

    def get(self, request, job_id):
        from apps.certificates.models import BackgroundJob

        job = BackgroundJob.objects.filter(id=job_id).first()
        if not job:
            return Response({"detail": "Job not found."}, status=status.HTTP_404_NOT_FOUND)
        if request.user.role != UserRole.ADMIN and job.created_by_id != request.user.id:
            return Response({"detail": "Access denied."}, status=status.HTTP_403_FORBIDDEN)
        return Response(
            {
                "id": str(job.id),
                "job_type": job.job_type,
                "status": job.status,
                "total_items": job.total_items,
                "processed_items": job.processed_items,
                "result": job.result_json,
                "error": job.error,
            }
        )


# ------------------------------------------------------------------
# ADMINISTRATOR CERTIFICATE APPROVALS & ISSUANCE AUTHORITY
# ------------------------------------------------------------------
class AdminRequestListView(APIView):
    permission_classes = [IsAdminRole]

    def get(self, request):
        qs = (
            CertificateRequest.objects.select_related(
                "student", "certificate_type", "issued_certificate", "reviewed_by", "admin_reviewed_by"
            )
            .prefetch_related("attachments")
            .all()
        )
        status_f = request.query_params.get("status", "").strip().upper()
        if status_f:
            qs = qs.filter(status=status_f)
        ct_id = request.query_params.get("certificate_type_id", "").strip()
        if ct_id:
            qs = qs.filter(certificate_type_id=ct_id)
        q = request.query_params.get("q", "").strip()
        if q:
            qs = qs.filter(
                Q(reference_number__icontains=q)
                | Q(student__full_name__icontains=q)
                | Q(student__registration_number__icontains=q)
                | Q(certificate_type__name__icontains=q)
            )
        page = parse_positive_int(request.query_params.get("page"), 1, min_val=1, max_val=10000)
        page_size = parse_positive_int(request.query_params.get("page_size"), 50, min_val=1, max_val=200)
        total = qs.count()
        offset = (page - 1) * page_size
        page_items = list(qs[offset:offset + page_size])
        m_map = _master_map_for_requests(page_items)
        return Response({
            "results": [
                _serialize_request(r, include_internal=True, master_rec=m_map.get((r.student.registration_number or "").casefold()))
                for r in page_items
            ],
            "total": total,
            "page": page,
            "page_size": page_size,
        })


class AdminRequestDetailView(APIView):
    permission_classes = [IsAdminRole]

    def get(self, request, request_id):
        req_obj = (
            CertificateRequest.objects.select_related(
                "student", "certificate_type", "issued_certificate", "reviewed_by", "admin_reviewed_by"
            )
            .prefetch_related("attachments")
            .filter(id=request_id)
            .first()
        )
        if not req_obj:
            return Response({"detail": "Request not found."}, status=status.HTTP_404_NOT_FOUND)
        report = build_verification_report(req_obj, request.user)
        data = _serialize_request(req_obj, include_internal=True)
        data["verification_report"] = report
        return Response({"request": data})


class AdminRequestDecisionView(APIView):
    permission_classes = [IsAdminRole]

    def post(self, request, request_id):
        decision = str(request.data.get("decision", "")).strip().lower()
        comments = str(request.data.get("comments", "")).strip()
        reason = str(request.data.get("rejection_reason", "")).strip() or comments
        expected_version = request.data.get("version")

        admin_mutable = {
            RequestStatus.SUBMITTED,
            RequestStatus.UNDER_REVIEW,
            RequestStatus.ADDITIONAL_INFO_REQUIRED,
            RequestStatus.FACULTY_APPROVED,
            RequestStatus.PENDING_ADMIN_APPROVAL,
        }

        with transaction.atomic():
            qs = CertificateRequest.objects.select_related("student", "certificate_type").filter(id=request_id)
            if connection.features.has_select_for_update:
                qs = qs.select_for_update()
            req_obj = qs.first()
            if not req_obj:
                return Response({"detail": "Request not found."}, status=status.HTTP_404_NOT_FOUND)

            if expected_version is not None:
                try:
                    exp_ver_int = int(expected_version)
                except (TypeError, ValueError):
                    return Response({"detail": "Invalid version value."}, status=status.HTTP_400_BAD_REQUEST)
                if exp_ver_int != int(req_obj.version or 1):
                    return Response(
                        {"detail": "Request was modified concurrently. Refresh and retry."},
                        status=status.HTTP_409_CONFLICT,
                    )
            if req_obj.status not in admin_mutable:
                return Response(
                    {"detail": f"Cannot perform administrator decision while request is in '{req_obj.status}' state."},
                    status=status.HTTP_409_CONFLICT,
                )

            now = timezone.now()
            req_obj.version = (req_obj.version or 1) + 1

            if decision == "approve":
                ct = req_obj.certificate_type
                if ct.require_faculty_approval and not ct.allow_direct_admin_approval and req_obj.faculty_decision != "APPROVED":
                    return Response(
                        {"detail": "Faculty approval is required before administrator approval for this certificate type."},
                        status=status.HTTP_400_BAD_REQUEST,
                    )
                req_obj.status = RequestStatus.ADMIN_APPROVED
                req_obj.admin_decision = "APPROVED"
                req_obj.admin_reviewed_by = request.user
                req_obj.admin_reviewed_at = now
                req_obj.admin_comments = comments
                _append_approval_history(req_obj, request.user, "ADMIN_APPROVED", req_obj.status, comments)
                req_obj.save()
                notify_student(
                    req_obj.student,
                    "Administrator Approved",
                    f"Your request {req_obj.reference_number} has been approved by the administrator and is ready for generation.",
                    str(req_obj.id),
                )
                record_audit(
                    action="admin_approved_certificate_request",
                    request=request,
                    target_type="CertificateRequest",
                    target_id=str(req_obj.id),
                    details={"reference_number": req_obj.reference_number, "certificate_type": ct.name},
                )

            elif decision == "reject":
                if not reason:
                    return Response({"detail": "Rejection reason is required."}, status=status.HTTP_400_BAD_REQUEST)
                req_obj.status = RequestStatus.REJECTED
                req_obj.admin_decision = "REJECTED"
                req_obj.admin_reviewed_by = request.user
                req_obj.admin_reviewed_at = now
                req_obj.admin_comments = comments
                req_obj.rejection_reason = reason
                _append_approval_history(req_obj, request.user, "ADMIN_REJECTED", req_obj.status, reason)
                req_obj.save()
                notify_student(
                    req_obj.student,
                    "Request Rejected by Administrator",
                    f"Request {req_obj.reference_number} was rejected: {reason}",
                    str(req_obj.id),
                )
                record_audit(
                    action="admin_rejected_certificate_request",
                    request=request,
                    target_type="CertificateRequest",
                    target_id=str(req_obj.id),
                    details={"reason": reason},
                )

            elif decision == "request_info":
                if not comments:
                    return Response({"detail": "Specify what additional information is required."}, status=status.HTTP_400_BAD_REQUEST)
                req_obj.status = RequestStatus.ADDITIONAL_INFO_REQUIRED
                req_obj.admin_decision = "INFO_REQUIRED"
                req_obj.admin_reviewed_by = request.user
                req_obj.admin_reviewed_at = now
                req_obj.admin_comments = comments
                _append_approval_history(req_obj, request.user, "ADMIN_REQUESTED_INFO", req_obj.status, comments)
                req_obj.save()
                notify_student(
                    req_obj.student,
                    "Additional Information Required",
                    f"Request {req_obj.reference_number}: {comments}",
                    str(req_obj.id),
                )
                record_audit(action="admin_requested_info", request=request, target_type="CertificateRequest", target_id=str(req_obj.id))

            elif decision == "under_review":
                req_obj.status = RequestStatus.UNDER_REVIEW
                req_obj.admin_decision = "UNDER_REVIEW"
                req_obj.admin_reviewed_by = request.user
                req_obj.admin_reviewed_at = now
                req_obj.admin_comments = comments
                _append_approval_history(
                    req_obj, request.user, "ADMIN_MARKED_UNDER_REVIEW", req_obj.status, comments or "Marked under review by administrator"
                )
                req_obj.save()
                notify_student(
                    req_obj.student,
                    "Application Under Review",
                    f"Your request {req_obj.reference_number} is currently under review by administration.",
                    str(req_obj.id),
                )
                record_audit(
                    action="admin_marked_under_review",
                    request=request,
                    target_type="CertificateRequest",
                    target_id=str(req_obj.id),
                    details={"status": req_obj.status},
                )

            elif decision == "return_to_faculty":
                req_obj.status = RequestStatus.UNDER_REVIEW
                req_obj.admin_decision = "RETURNED"
                req_obj.admin_reviewed_by = request.user
                req_obj.admin_reviewed_at = now
                req_obj.admin_comments = comments or "Returned to faculty for further review."
                _append_approval_history(req_obj, request.user, "RETURNED_TO_FACULTY", req_obj.status, req_obj.admin_comments)
                req_obj.save()
                record_audit(action="admin_returned_to_faculty", request=request, target_type="CertificateRequest", target_id=str(req_obj.id))
            else:
                return Response({"detail": "Invalid decision."}, status=status.HTTP_400_BAD_REQUEST)

        return Response({"request": _serialize_request(req_obj, include_internal=True)})


class AdminGenerateCertificateView(APIView):
    permission_classes = [IsAdminRole]

    def post(self, request, request_id):
        req_obj = CertificateRequest.objects.select_related("student", "certificate_type").filter(id=request_id).first()
        if not req_obj:
            return Response({"detail": "Request not found."}, status=status.HTTP_404_NOT_FOUND)

        try:
            reissue = parse_strict_bool(request.data.get("reissue", False), "reissue")
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        reissue_reason = str(request.data.get("reissue_reason", "")).strip()
        existing = getattr(req_obj, "issued_certificate", None)

        if existing and not existing.is_revoked and not reissue:
            return Response(
                {"detail": "Certificate already issued. Duplicate generation is blocked; use controlled reissue if a correction is needed."},
                status=status.HTTP_409_CONFLICT,
            )

        ct = req_obj.certificate_type
        allowed_statuses = (
            (RequestStatus.ADMIN_APPROVED, RequestStatus.GENERATION_PENDING, RequestStatus.REVOKED, RequestStatus.ISSUED)
            if reissue
            else (RequestStatus.ADMIN_APPROVED, RequestStatus.GENERATION_PENDING, RequestStatus.REVOKED)
        )
        if ct.require_admin_approval and req_obj.status not in allowed_statuses:
            return Response(
                {"detail": "Administrator approval is required before generation."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not ct.require_admin_approval and req_obj.status not in (
            RequestStatus.APPROVED, RequestStatus.ADMIN_APPROVED, RequestStatus.GENERATION_PENDING, RequestStatus.REVOKED, RequestStatus.ISSUED
        ):
            return Response({"detail": "Request must be approved before generation."}, status=status.HTTP_400_BAD_REQUEST)

        if existing and reissue:
            if not reissue_reason:
                return Response({"detail": "Reissue reason is required."}, status=status.HTTP_400_BAD_REQUEST)
            old_cert_num = existing.certificate_number
        else:
            old_cert_num = None

        try:
            issued = generate_certificate_for_request(req_obj, request.user, reissue=reissue)
        except Exception as exc:
            return Response(
                {"detail": safe_error_message(exc, "Certificate generation could not be completed. Verify template and student record fields.")},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if old_cert_num:
            _append_approval_history(req_obj, request.user, "CONTROLLED_REISSUE_INITIATED", RequestStatus.ISSUED, f"Replaced {old_cert_num}: {reissue_reason}")

        _append_approval_history(req_obj, request.user, "CERTIFICATE_ISSUED", RequestStatus.ISSUED, issued.certificate_number)
        req_obj.save(update_fields=["approval_history_json"])
        notify_student(
            req_obj.student,
            "Certificate Issued",
            f"Your certificate ({issued.certificate_number}) for {ct.name} has been generated. Self-download stays disabled until enabled by faculty or administration.",
            str(req_obj.id),
        )
        record_audit(
            action="admin_certificate_generated",
            request=request,
            target_type="IssuedCertificate",
            target_id=str(issued.id),
            details={"certificate_number": issued.certificate_number, "request_id": str(req_obj.id), "reissue": reissue},
        )
        return Response({"request": _serialize_request(req_obj, include_internal=True)})


class AdminBatchGenerateView(APIView):
    permission_classes = [IsAdminRole]

    def post(self, request):
        ids = request.data.get("request_ids") or []
        if not ids:
            return Response({"detail": "No requests selected."}, status=status.HTTP_400_BAD_REQUEST)
        qs = CertificateRequest.objects.select_related("student", "certificate_type").filter(id__in=ids)
        succeeded, failed = [], []
        for req_obj in qs:
            if req_obj.certificate_type.require_admin_approval and req_obj.status not in (RequestStatus.ADMIN_APPROVED, RequestStatus.GENERATION_PENDING):
                failed.append({"id": str(req_obj.id), "error": "Administrator approval required"})
                continue
            if not req_obj.certificate_type.require_admin_approval and req_obj.status not in (RequestStatus.APPROVED, RequestStatus.ADMIN_APPROVED, RequestStatus.GENERATION_PENDING):
                failed.append({"id": str(req_obj.id), "error": "Not approved"})
                continue
            if getattr(req_obj, "issued_certificate", None) and not req_obj.issued_certificate.is_revoked:
                failed.append({"id": str(req_obj.id), "error": "Already issued"})
                continue
            try:
                issued = generate_certificate_for_request(req_obj, request.user)
                _append_approval_history(req_obj, request.user, "CERTIFICATE_ISSUED", RequestStatus.ISSUED, issued.certificate_number)
                req_obj.save(update_fields=["approval_history_json"])
                notify_student(
                    req_obj.student,
                    "Certificate Issued",
                    f"Certificate {issued.certificate_number} has been generated. Self-download stays disabled until enabled by faculty or administration.",
                    str(req_obj.id),
                )
                succeeded.append({"id": str(req_obj.id), "certificate_number": issued.certificate_number})
            except Exception as exc:
                failed.append(
                    {
                        "id": str(req_obj.id),
                        "error": safe_error_message(exc, "Certificate generation failed validation."),
                    }
                )
        record_audit(
            action="admin_batch_certificates_generated",
            request=request,
            details={"succeeded": len(succeeded), "failed": len(failed)},
        )
        return Response({"succeeded": succeeded, "failed": failed})


class AdminRevokeCertificateView(APIView):
    permission_classes = [IsAdminRole]

    def post(self, request, cert_id):
        reason = str(request.data.get("reason", "")).strip()
        if not reason:
            return Response({"detail": "Revocation reason is required."}, status=status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            cert_qs = IssuedCertificate.objects.select_related("request", "student").filter(id=cert_id)
            if connection.features.has_select_for_update:
                cert_qs = cert_qs.select_for_update()
            cert = cert_qs.first()
            if not cert:
                return Response({"detail": "Certificate not found."}, status=status.HTTP_404_NOT_FOUND)
            if cert.is_revoked:
                return Response({"detail": "Certificate is already revoked."}, status=status.HTTP_409_CONFLICT)

            cert.is_revoked = True
            cert.revoked_by = request.user
            cert.revoked_at = timezone.now()
            cert.revocation_reason = reason
            cert.save(update_fields=["is_revoked", "revoked_by", "revoked_at", "revocation_reason"])

            req_obj = cert.request
            req_obj.status = RequestStatus.REVOKED
            _append_approval_history(req_obj, request.user, "CERTIFICATE_REVOKED", RequestStatus.REVOKED, f"{cert.certificate_number}: {reason}")
            req_obj.save(update_fields=["status", "approval_history_json", "updated_at"])

        notify_student(
            cert.student,
            "Certificate Revoked",
            f"Certificate {cert.certificate_number} has been revoked: {reason}",
            str(req_obj.id),
        )
        record_audit(
            action="admin_certificate_revoked",
            request=request,
            target_type="IssuedCertificate",
            target_id=str(cert.id),
            details={"certificate_number": cert.certificate_number, "reason": reason},
        )
        return Response({"request": _serialize_request(req_obj, include_internal=True)})


class AdminCancelJobView(APIView):
    permission_classes = [IsAdminRole]

    def post(self, request, job_id):
        from apps.certificates.models import BackgroundJob

        job = BackgroundJob.objects.filter(id=job_id).first()
        if not job:
            return Response({"detail": "Job not found."}, status=status.HTTP_404_NOT_FOUND)
        if job.status in ("COMPLETED", "FAILED", "CANCELLED"):
            return Response({"detail": f"Job already {job.status.lower()}."}, status=status.HTTP_400_BAD_REQUEST)
        job.status = "CANCELLED"
        job.save(update_fields=["status", "updated_at"])
        record_audit(action="admin_cancelled_job", request=request, target_type="BackgroundJob", target_id=str(job.id))
        return Response({"id": str(job.id), "status": job.status})


class AdminJobListView(APIView):
    """List background jobs including failure reasons and retry attempts for Admin inspection."""

    permission_classes = [IsAdminRole]

    def get(self, request):
        from apps.certificates.models import BackgroundJob

        status_f = str(request.query_params.get("status", "")).strip().upper()
        qs = BackgroundJob.objects.all()
        if status_f:
            qs = qs.filter(status=status_f)
        return Response(
            {
                "results": [
                    {
                        "id": str(j.id),
                        "job_type": j.job_type,
                        "status": j.status,
                        "total_items": j.total_items,
                        "processed_items": j.processed_items,
                        "attempts": j.attempts,
                        "max_attempts": j.max_attempts,
                        "error": j.error,
                        "result": j.result_json,
                        "created_at": j.created_at.isoformat(),
                        "updated_at": j.updated_at.isoformat(),
                    }
                    for j in qs[:50]
                ]
            }
        )


class AdminJobRetryView(APIView):
    """Manually recover a FAILED or CANCELLED background job without duplicating issued certificates."""

    permission_classes = [IsAdminRole]

    def post(self, request, job_id):
        from apps.certificates.jobs import retry_failed_job
        from apps.certificates.models import BackgroundJob

        job = BackgroundJob.objects.filter(id=job_id).first()
        if not job:
            return Response({"detail": "Background job not found."}, status=status.HTTP_404_NOT_FOUND)
        try:
            updated = retry_failed_job(job, request.user)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_409_CONFLICT)
        return Response(
            {
                "id": str(updated.id),
                "status": updated.status,
                "attempts": updated.attempts,
                "max_attempts": updated.max_attempts,
            }
        )
