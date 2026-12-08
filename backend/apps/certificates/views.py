"""Student, Faculty, and Administrator Certificate Workflow, Template, Question, Event & Generation APIs."""

from __future__ import annotations

import uuid
from datetime import date
from pathlib import Path

from django.conf import settings
from django.db.models import Q
from django.http import HttpResponse
from rest_framework import status
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.models import UserRole
from apps.accounts.permissions import IsActivePortalUser, IsAdminRole, IsFacultyOrAdmin, IsStudentRole, faculty_has_perm
from apps.audit.services import notify_student, record_audit
from apps.certificates.models import (
    CertificateRequest,
    CertificateTemplate,
    CertificateType,
    Event,
    IssuedCertificate,
    QuestionDefinition,
    RequestAttachment,
    RequestStatus,
)
from apps.certificates.pdf_service import (
    generate_certificate_for_request,
    inspect_and_store_template,
    load_decrypted_certificate_pdf,
    render_template_preview_png,
)
from apps.masterdata.models import CertificateField, StudentMasterRecord


def _serialize_question(q: QuestionDefinition) -> dict:
    return {
        "id": str(q.id),
        "order": q.order,
        "version": q.version,
        "question_text": q.question_text,
        "answer_type": q.answer_type,
        "options_json": q.options_json,
        "is_required": q.is_required,
        "requires_document": q.requires_document,
        "conditional_rule_json": q.conditional_rule_json,
        "eligibility_rule_json": q.eligibility_rule_json,
        "is_active": q.is_active,
    }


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
        "question_version": ct.question_version,
    }


def _serialize_request(req: CertificateRequest, include_internal: bool = False) -> dict:
    issued = getattr(req, "issued_certificate", None)
    data = {
        "id": str(req.id),
        "reference_number": req.reference_number,
        "student_id": str(req.student_id),
        "student_name": req.student.full_name or req.student.username,
        "registration_number": req.student.registration_number,
        "department": req.student.department,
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
            }
            if issued
            else None
        ),
        "submitted_at": req.submitted_at.isoformat(),
        "updated_at": req.updated_at.isoformat(),
    }
    if include_internal:
        data["internal_notes"] = req.internal_notes
    return data


def _evaluate_answers_and_eligibility(cert_type: CertificateType, answers: list[dict]) -> tuple[bool, list[str], bool]:
    """Validate required questions & conditional eligibility rules.

    Returns (eligibility_passed, flags, block_submission).
    """
    questions = list(
        QuestionDefinition.objects.filter(
            certificate_type=cert_type, version=cert_type.question_version, is_active=True
        ).order_by("order")
    )
    ans_by_order = {int(a.get("order", 0)): a.get("answer", "") for a in answers if a.get("order") is not None}
    ans_by_qid = {str(a.get("question_id", "")): a.get("answer", "") for a in answers if a.get("question_id")}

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

        val = str(ans_by_qid.get(str(q.id)) or ans_by_order.get(q.order) or "").strip()
        if q.is_required and not val and q.answer_type != "file_upload":
            raise ValueError(f"Question {q.order} is required: '{q.question_text}'.")

        elig = q.eligibility_rule_json or {}
        if elig.get("expected_answer"):
            if val.lower() != str(elig["expected_answer"]).strip().lower():
                eligibility_passed = False
                msg = f"Q{q.order}: expected '{elig['expected_answer']}', got '{val or 'blank'}'."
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
        dept = (request.user.department or "").strip().lower()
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
        qs = QuestionDefinition.objects.filter(
            certificate_type=ct, version=ct.question_version, is_active=True
        ).order_by("order")
        return Response({"certificate_type": _serialize_cert_type(ct), "questions": [_serialize_question(q) for q in qs]})


class StudentRequestListCreateView(APIView):
    permission_classes = [IsStudentRole]

    def get(self, request):
        reqs = (
            CertificateRequest.objects.filter(student=request.user)
            .select_related("student", "certificate_type", "issued_certificate")
            .prefetch_related("attachments")
        )
        return Response({"results": [_serialize_request(r) for r in reqs]})

    def post(self, request):
        ct_id = request.data.get("certificate_type_id")
        answers = request.data.get("answers") or []
        ct = CertificateType.objects.filter(id=ct_id, is_enabled=True).first()
        if not ct:
            return Response({"detail": "Certificate type is not available."}, status=status.HTTP_400_BAD_REQUEST)

        # Department eligibility check
        if ct.allowed_departments:
            if (request.user.department or "").strip().lower() not in [d.lower() for d in ct.allowed_departments]:
                return Response({"detail": "This certificate type is not enabled for your department."}, status=status.HTTP_403_FORBIDDEN)

        try:
            elig_ok, flags, block = _evaluate_answers_and_eligibility(ct, answers)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        if block:
            return Response(
                {"detail": "Eligibility requirement not satisfied: " + "; ".join(flags)},
                status=status.HTTP_400_BAD_REQUEST,
            )

        count = CertificateRequest.objects.count() + 1
        ref_no = f"REQ-{date.today().year}-{count:05d}"
        req_obj = CertificateRequest.objects.create(
            reference_number=ref_no,
            student=request.user,
            certificate_type=ct,
            status=RequestStatus.SUBMITTED,
            question_version=ct.question_version,
            answers_json=answers,
            eligibility_passed=elig_ok,
            eligibility_flags=flags,
            revision_history_json=[{"action": "submitted", "answers": answers}],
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
        req_obj = CertificateRequest.objects.filter(id=request_id).first()
        if not req_obj or req_obj.student_id != request.user.id:
            return Response({"detail": "Request not found."}, status=status.HTTP_404_NOT_FOUND)
        if req_obj.status != RequestStatus.ADDITIONAL_INFO_REQUIRED:
            return Response({"detail": "Only requests awaiting additional information can be resubmitted."}, status=status.HTTP_400_BAD_REQUEST)

        answers = request.data.get("answers") or req_obj.answers_json
        req_obj.revision_history_json = [
            *req_obj.revision_history_json,
            {"action": "resubmitted", "previous_answers": req_obj.answers_json, "new_answers": answers},
        ]
        req_obj.answers_json = answers
        req_obj.status = RequestStatus.SUBMITTED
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
        f = request.FILES.get("file")
        if not f:
            return Response({"detail": "No file uploaded."}, status=status.HTTP_400_BAD_REQUEST)
        raw = f.read()
        if len(raw) > getattr(settings, "MAX_ATTACHMENT_UPLOAD_BYTES", 5 * 1024 * 1024):
            return Response({"detail": "Attachment exceeds 5 MB limit."}, status=status.HTTP_400_BAD_REQUEST)
        if not (raw.startswith(b"%PDF-") or raw.startswith(b"\x89PNG") or raw.startswith(b"\xff\xd8\xff")):
            return Response({"detail": "Only PDF, PNG, or JPG attachments are permitted."}, status=status.HTTP_400_BAD_REQUEST)

        att_dir = Path(settings.PRIVATE_STORAGE_ROOT) / "attachments"
        att_dir.mkdir(parents=True, exist_ok=True)
        att_id = uuid.uuid4()
        sname = f"{att_id}.bin"
        (att_dir / sname).write_bytes(raw)
        att = RequestAttachment.objects.create(
            id=att_id,
            request=req_obj,
            original_filename=f.name,
            storage_name=sname,
            content_type=f.content_type or "application/octet-stream",
            size_bytes=len(raw),
        )
        return Response({"id": str(att.id), "original_filename": att.original_filename}, status=status.HTTP_201_CREATED)


class CertificateDownloadView(APIView):
    """Download generated certificate PDF with strict ownership / faculty RBAC check."""

    permission_classes = [IsActivePortalUser]

    def get(self, request, cert_id):
        cert = IssuedCertificate.objects.select_related("student", "certificate_type").filter(id=cert_id).first()
        if not cert:
            return Response({"detail": "Certificate not found."}, status=status.HTTP_404_NOT_FOUND)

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
        elif request.user.role == UserRole.FACULTY:
            if not faculty_has_perm(request.user, "can_view_requests", cert_type_id=str(cert.certificate_type_id)):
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
        safe_name = cert.certificate_number.replace("/", "_").replace(" ", "_")
        resp["Content-Disposition"] = f'attachment; filename="{safe_name}.pdf"'
        return resp


# ------------------------------------------------------------------
# FACULTY PORTAL ENDPOINTS (Granular Server-Enforced Permissions)
# ------------------------------------------------------------------
class FacultyDashboardView(APIView):
    permission_classes = [IsFacultyOrAdmin]

    def get(self, request):
        qs = CertificateRequest.objects.all()
        if request.user.role == UserRole.FACULTY:
            fp = getattr(request.user, "faculty_permissions", None)
            if fp and fp.allowed_certificate_type_ids:
                qs = qs.filter(certificate_type_id__in=fp.allowed_certificate_type_ids)
        return Response(
            {
                "incoming": qs.count(),
                "pending": qs.filter(status=RequestStatus.SUBMITTED).count(),
                "under_review": qs.filter(status=RequestStatus.UNDER_REVIEW).count(),
                "approved": qs.filter(status=RequestStatus.APPROVED).count(),
                "rejected": qs.filter(status=RequestStatus.REJECTED).count(),
                "awaiting_generation": qs.filter(status__in=[RequestStatus.APPROVED, RequestStatus.GENERATION_PENDING]).count(),
                "issued": qs.filter(status=RequestStatus.ISSUED).count(),
            }
        )


class FacultyRequestListView(APIView):
    permission_classes = [IsFacultyOrAdmin]

    def get(self, request):
        if not faculty_has_perm(request.user, "can_view_requests"):
            return Response({"detail": "You do not have permission to view requests."}, status=status.HTTP_403_FORBIDDEN)
        qs = (
            CertificateRequest.objects.select_related("student", "certificate_type", "issued_certificate")
            .prefetch_related("attachments")
            .all()
        )
        if request.user.role == UserRole.FACULTY:
            fp = getattr(request.user, "faculty_permissions", None)
            if fp and fp.allowed_certificate_type_ids:
                qs = qs.filter(certificate_type_id__in=fp.allowed_certificate_type_ids)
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
        return Response({"results": [_serialize_request(r, include_internal=True) for r in qs[:200]]})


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
        if not faculty_has_perm(request.user, "can_view_requests", cert_type_id=str(req_obj.certificate_type_id)):
            return Response({"detail": "Not authorized for this certificate type."}, status=status.HTTP_403_FORBIDDEN)

        # Include only faculty-permitted student master fields
        master_rec = StudentMasterRecord.objects.filter(registration_number__iexact=req_obj.student.registration_number).first()
        permitted_fields = []
        if master_rec:
            for f in CertificateField.objects.filter(is_enabled=True, visible_to_faculty=True):
                permitted_fields.append(
                    {"key": f.key, "label": f.label, "value": master_rec.values_by_field_id.get(str(f.id), "")}
                )
        data = _serialize_request(req_obj, include_internal=True)
        data["student_master_fields"] = permitted_fields
        return Response({"request": data})

    def patch(self, request, request_id):
        req_obj = CertificateRequest.objects.select_related("student", "certificate_type").filter(id=request_id).first()
        if not req_obj:
            return Response({"detail": "Request not found."}, status=status.HTTP_404_NOT_FOUND)
        if not faculty_has_perm(request.user, "can_edit_student_info", cert_type_id=str(req_obj.certificate_type_id)):
            return Response({"detail": "You do not have permission to edit student information."}, status=status.HTTP_403_FORBIDDEN)
        stu = req_obj.student
        if "full_name" in request.data and str(request.data["full_name"]).strip():
            stu.full_name = str(request.data["full_name"]).strip()
        if "department" in request.data:
            stu.department = str(request.data["department"]).strip()
        stu.save(update_fields=["full_name", "department"])
        record_audit(
            action="faculty_edited_student_info",
            request=request,
            target_type="User",
            target_id=str(stu.id),
            details={"request_id": str(req_obj.id)},
        )
        return Response({"request": _serialize_request(req_obj, include_internal=True)})


class FacultyRequestDecisionView(APIView):
    permission_classes = [IsFacultyOrAdmin]

    def post(self, request, request_id):
        req_obj = CertificateRequest.objects.select_related("student", "certificate_type").filter(id=request_id).first()
        if not req_obj:
            return Response({"detail": "Request not found."}, status=status.HTTP_404_NOT_FOUND)

        decision = str(request.data.get("decision", "")).strip().lower()
        ct_id = str(req_obj.certificate_type_id)
        ev_id = str(req_obj.certificate_type.event_id) if req_obj.certificate_type.event_id else None
        comments = str(request.data.get("comments", "")).strip()
        internal_notes = str(request.data.get("internal_notes", ""))

        if internal_notes:
            req_obj.internal_notes = internal_notes

        if decision == "approve":
            if not faculty_has_perm(request.user, "can_approve", cert_type_id=ct_id, event_id=ev_id):
                record_audit(action="unauthorized_approval_attempt", request=request, target_id=str(req_obj.id), success=False)
                return Response({"detail": "You do not have permission to approve this request."}, status=status.HTTP_403_FORBIDDEN)
            req_obj.status = RequestStatus.APPROVED
            req_obj.faculty_comments = comments
            req_obj.reviewed_by = request.user
            req_obj.save()
            notify_student(req_obj.student, "Request Approved", f"Your request {req_obj.reference_number} was approved.", str(req_obj.id))
            record_audit(action="request_approved", request=request, target_type="CertificateRequest", target_id=str(req_obj.id))

        elif decision == "reject":
            if not faculty_has_perm(request.user, "can_reject", cert_type_id=ct_id, event_id=ev_id):
                return Response({"detail": "You do not have permission to reject this request."}, status=status.HTTP_403_FORBIDDEN)
            reason = str(request.data.get("rejection_reason", "")).strip() or comments
            if not reason:
                return Response({"detail": "Rejection reason is required."}, status=status.HTTP_400_BAD_REQUEST)
            req_obj.status = RequestStatus.REJECTED
            req_obj.rejection_reason = reason
            req_obj.faculty_comments = comments
            req_obj.reviewed_by = request.user
            req_obj.save()
            notify_student(req_obj.student, "Request Rejected", f"Request {req_obj.reference_number} rejected: {reason}", str(req_obj.id))
            record_audit(action="request_rejected", request=request, target_type="CertificateRequest", target_id=str(req_obj.id), details={"reason": reason})

        elif decision == "request_info":
            if not faculty_has_perm(request.user, "can_request_info", cert_type_id=ct_id, event_id=ev_id):
                return Response({"detail": "Permission denied."}, status=status.HTTP_403_FORBIDDEN)
            if not comments:
                return Response({"detail": "Please specify what additional information is required."}, status=status.HTTP_400_BAD_REQUEST)
            req_obj.status = RequestStatus.ADDITIONAL_INFO_REQUIRED
            req_obj.faculty_comments = comments
            req_obj.reviewed_by = request.user
            req_obj.save()
            notify_student(req_obj.student, "Additional Information Required", f"Request {req_obj.reference_number}: {comments}", str(req_obj.id))
            record_audit(action="request_info_asked", request=request, target_type="CertificateRequest", target_id=str(req_obj.id))
        else:
            return Response({"detail": "Invalid decision."}, status=status.HTTP_400_BAD_REQUEST)

        return Response({"request": _serialize_request(req_obj, include_internal=True)})


class FacultyGenerateCertificateView(APIView):
    permission_classes = [IsFacultyOrAdmin]

    def post(self, request, request_id):
        req_obj = CertificateRequest.objects.select_related("student", "certificate_type").filter(id=request_id).first()
        if not req_obj:
            return Response({"detail": "Request not found."}, status=status.HTTP_404_NOT_FOUND)
        if not faculty_has_perm(request.user, "can_generate_certificates", cert_type_id=str(req_obj.certificate_type_id)):
            return Response({"detail": "You do not have permission to generate certificates."}, status=status.HTTP_403_FORBIDDEN)
        if req_obj.status not in (RequestStatus.APPROVED, RequestStatus.GENERATION_PENDING, RequestStatus.ISSUED):
            return Response({"detail": "Only approved requests can be generated."}, status=status.HTTP_400_BAD_REQUEST)

        try:
            issued = generate_certificate_for_request(req_obj, request.user)
        except Exception as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        notify_student(
            req_obj.student,
            "Certificate Issued",
            f"Your certificate ({issued.certificate_number}) for {req_obj.certificate_type.name} is ready for download.",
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
        qs = CertificateRequest.objects.select_related("student", "certificate_type").filter(
            id__in=ids, status__in=[RequestStatus.APPROVED, RequestStatus.GENERATION_PENDING]
        )
        succeeded, failed = [], []
        for req_obj in qs:
            if not faculty_has_perm(request.user, "can_generate_certificates", cert_type_id=str(req_obj.certificate_type_id)):
                failed.append({"id": str(req_obj.id), "error": "Permission denied"})
                continue
            try:
                issued = generate_certificate_for_request(req_obj, request.user)
                notify_student(req_obj.student, "Certificate Issued", f"Certificate {issued.certificate_number} is ready.", str(req_obj.id))
                succeeded.append({"id": str(req_obj.id), "certificate_number": issued.certificate_number})
            except Exception as exc:
                failed.append({"id": str(req_obj.id), "error": str(exc)})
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
                "total_faculty": User.objects.filter(role=UserRole.FACULTY).count(),
                "active_certificate_types": CertificateType.objects.filter(is_enabled=True).count(),
                "pending_requests": CertificateRequest.objects.filter(status__in=[RequestStatus.SUBMITTED, RequestStatus.UNDER_REVIEW]).count(),
                "approved_requests": CertificateRequest.objects.filter(status=RequestStatus.APPROVED).count(),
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
    permission_classes = [IsActivePortalUser]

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
    permission_classes = [IsActivePortalUser]

    def get(self, request):
        cts = CertificateType.objects.select_related("event", "template").all()
        return Response({"results": [_serialize_cert_type(ct) for ct in cts]})

    def post(self, request):
        if request.user.role != UserRole.ADMIN:
            return Response({"detail": "Admin permission required."}, status=status.HTTP_403_FORBIDDEN)
        name = str(request.data.get("name", "")).strip()
        if not name:
            return Response({"detail": "Certificate type name is required."}, status=status.HTTP_400_BAD_REQUEST)
        ct = CertificateType.objects.create(
            name=name,
            category=str(request.data.get("category", "Participation")).strip(),
            description=str(request.data.get("description", "")).strip(),
            event_id=request.data.get("event_id") or None,
            template_id=request.data.get("template_id") or None,
            allowed_departments=request.data.get("allowed_departments") or [],
            numbering_config_json=request.data.get("numbering_config_json")
            or {
                "prefix": "KARE",
                "department_code": "CSE",
                "event_code": name.split()[0],
                "year": "2026",
                "starting_number": 1,
                "digits": 3,
                "format_pattern": "{prefix}/{department}/{event_code}/{year} {serial}",
                "spaced_digits": False,
                "underline_serial": True,
            },
        )
        record_audit(action="certificate_type_created", request=request, target_type="CertificateType", target_id=str(ct.id), details={"name": ct.name})
        return Response({"certificate_type": _serialize_cert_type(ct)}, status=status.HTTP_201_CREATED)


class CertificateTypeDetailView(APIView):
    permission_classes = [IsAdminRole]

    def patch(self, request, type_id):
        ct = CertificateType.objects.filter(id=type_id).first()
        if not ct:
            return Response({"detail": "Certificate type not found."}, status=status.HTTP_404_NOT_FOUND)
        for attr in ("name", "category", "description", "is_enabled", "allowed_departments", "numbering_config_json", "event_id", "template_id"):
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
        new_version = ct.question_version + 1
        created = []
        for idx, q in enumerate(questions_payload, start=1):
            qobj = QuestionDefinition.objects.create(
                certificate_type=ct,
                version=new_version,
                order=int(q.get("order", idx)),
                question_text=str(q.get("question_text", "")).strip(),
                answer_type=q.get("answer_type", "yes_no"),
                options_json=q.get("options_json") or [],
                is_required=bool(q.get("is_required", True)),
                requires_document=bool(q.get("requires_document", False)),
                conditional_rule_json=q.get("conditional_rule_json") or {},
                eligibility_rule_json=q.get("eligibility_rule_json") or {},
                is_active=True,
            )
            created.append(_serialize_question(qobj))
        ct.question_version = new_version
        ct.save(update_fields=["question_version"])
        record_audit(action="questions_updated", request=request, target_type="CertificateType", target_id=str(ct.id), details={"version": new_version})
        return Response({"question_version": new_version, "questions": created})


class TemplateUploadListView(APIView):
    permission_classes = [IsFacultyOrAdmin]
    parser_classes = [MultiPartParser]

    def get(self, request):
        tpls = CertificateTemplate.objects.all()
        return Response(
            {
                "results": [
                    {
                        "id": str(t.id),
                        "name": t.name,
                        "original_filename": t.original_filename,
                        "page_count": t.page_count,
                        "is_outlined_or_image": t.is_outlined_or_image,
                        "detection_warnings": t.detection_warnings,
                        "placeholders_json": t.placeholders_json,
                        "created_at": t.created_at.isoformat(),
                    }
                    for t in tpls
                ]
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
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        record_audit(action="template_uploaded", request=request, target_type="CertificateTemplate", target_id=str(tpl.id), details={"name": tpl.name, "placeholders": len(tpl.placeholders_json)})
        return Response(
            {
                "template": {
                    "id": str(tpl.id),
                    "name": tpl.name,
                    "original_filename": tpl.original_filename,
                    "page_count": tpl.page_count,
                    "is_outlined_or_image": tpl.is_outlined_or_image,
                    "detection_warnings": tpl.detection_warnings,
                    "placeholders_json": tpl.placeholders_json,
                }
            },
            status=status.HTTP_201_CREATED,
        )


class TemplateDetailView(APIView):
    permission_classes = [IsFacultyOrAdmin]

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

        values_by_key = {str(k).upper(): str(v) for k, v in (request.data.get("values") or {}).items()}
        numbering_cfg = request.data.get("numbering_config_json") or {}
        prefix_part = str(request.data.get("prefix_part", "KARE/CSE/Smartlink/2026 "))
        raw_serial = str(request.data.get("raw_serial", "017"))
        if "CERTIFICATE_NUMBER" not in values_by_key:
            values_by_key["CERTIFICATE_NUMBER"] = f"{prefix_part}{raw_serial}"

        preview = render_template_preview_png(
            template=tpl,
            values_by_key=values_by_key,
            numbering_config=numbering_cfg,
            prefix_part=prefix_part,
            raw_serial=raw_serial,
        )
        return Response(preview)


class FacultyBatchGenerateJobView(APIView):
    """Queue non-blocking server-side batch certificate generation."""

    permission_classes = [IsFacultyOrAdmin]

    def post(self, request):
        from apps.certificates.jobs import enqueue_batch_generation

        ids = request.data.get("request_ids") or []
        if not ids:
            return Response({"detail": "No requests selected."}, status=status.HTTP_400_BAD_REQUEST)
        job = enqueue_batch_generation(ids, request.user)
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
