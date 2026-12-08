"""Free, lightweight server-side background job runner for batch certificate generation."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from django.db import close_old_connections

from apps.accounts.models import User
from apps.accounts.permissions import faculty_has_perm
from apps.audit.services import notify_student, record_audit
from apps.certificates.models import BackgroundJob, CertificateRequest, RequestStatus
from apps.certificates.pdf_service import generate_certificate_for_request

_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="unicert_job")


def _run_batch_generation_task(job_id: str, request_ids: list[str], issuer_id: str) -> None:
    close_old_connections()
    job = BackgroundJob.objects.get(id=job_id)
    issuer = User.objects.filter(id=issuer_id).first()
    job.status = "RUNNING"
    job.save(update_fields=["status", "updated_at"])

    succeeded, failed = [], []
    try:
        qs = CertificateRequest.objects.select_related("student", "certificate_type").filter(
            id__in=request_ids, status__in=[RequestStatus.APPROVED, RequestStatus.GENERATION_PENDING]
        )
        for req_obj in qs:
            if not issuer or not faculty_has_perm(issuer, "can_generate_certificates", cert_type_id=str(req_obj.certificate_type_id)):
                failed.append({"id": str(req_obj.id), "error": "Permission denied"})
            else:
                try:
                    issued = generate_certificate_for_request(req_obj, issuer)
                    notify_student(
                        req_obj.student,
                        "Certificate Issued",
                        f"Certificate {issued.certificate_number} is ready.",
                        str(req_obj.id),
                    )
                    succeeded.append({"id": str(req_obj.id), "certificate_number": issued.certificate_number})
                except Exception as exc:
                    failed.append({"id": str(req_obj.id), "error": str(exc)})
            job.processed_items += 1
            job.save(update_fields=["processed_items", "updated_at"])

        job.status = "COMPLETED"
        job.result_json = {"succeeded": succeeded, "failed": failed}
        job.save(update_fields=["status", "result_json", "updated_at"])
        record_audit(
            action="certificates_batch_job_completed",
            actor=issuer,
            target_type="BackgroundJob",
            target_id=str(job.id),
            details={"succeeded": len(succeeded), "failed": len(failed)},
        )
    except Exception as exc:
        job.status = "FAILED"
        job.error = str(exc)
        job.save(update_fields=["status", "error", "updated_at"])
    finally:
        close_old_connections()


def enqueue_batch_generation(request_ids: list[str], issuer: User) -> BackgroundJob:
    job = BackgroundJob.objects.create(
        job_type="batch_certificate_generation",
        status="QUEUED",
        total_items=len(request_ids),
        created_by=issuer,
    )
    _EXECUTOR.submit(_run_batch_generation_task, str(job.id), [str(x) for x in request_ids], str(issuer.id))
    return job
