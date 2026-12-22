"""Persistent, crash-recoverable background job queue for batch PDF generation & Excel imports."""

from __future__ import annotations

import logging
import os
import socket
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from config.exceptions import safe_error_message
from django.db import IntegrityError, close_old_connections, connection, transaction
from django.db.models.functions import Lower
from django.utils import timezone

from apps.accounts.models import FacultyPermission, User, UserRole
from apps.audit.models import Notification
from apps.audit.services import record_audit, record_incident
from apps.certificates.models import BackgroundJob, CertificateRequest, JobStatus, RequestStatus, WorkerHeartbeat
from apps.certificates.pdf_service import generate_certificate_for_request

logger = logging.getLogger("unicert.jobs")
_EXECUTOR = ThreadPoolExecutor(max_workers=2, thread_name_prefix="unicert-job")


def _inline_worker_enabled() -> bool:
    mode = os.environ.get("WORKER_MODE", "inline").strip().lower()
    return mode != "external"


def _is_cancelled(job_id) -> bool:
    status_val = BackgroundJob.objects.filter(id=job_id).values_list("status", flat=True).first()
    return status_val == JobStatus.CANCELLED


def recover_stale_jobs() -> int:
    """Re-queue or fail jobs whose worker heartbeat expired past timeout_seconds."""
    now = timezone.now()
    recovered = 0
    with transaction.atomic():
        stale_qs = BackgroundJob.objects.filter(status=JobStatus.PROCESSING)
        if connection.features.has_select_for_update:
            stale_qs = stale_qs.select_for_update()
        for job in stale_qs:
            ref_ts = job.heartbeat_at or job.updated_at
            if ref_ts and (now - ref_ts).total_seconds() > max(job.timeout_seconds, 30):
                if job.attempts < job.max_attempts:
                    job.status = JobStatus.RETRYING
                    job.next_retry_at = now + timedelta(seconds=10 * max(1, job.attempts))
                    job.error = "Worker heartbeat timed out; scheduled for automatic retry."
                else:
                    job.status = JobStatus.FAILED
                    job.error = "Worker heartbeat timed out after maximum retry attempts."
                job.locked_by = ""
                job.save(update_fields=["status", "next_retry_at", "error", "locked_by", "updated_at"])
                recovered += 1
    return recovered


def _run_batch_generation_job(job: BackgroundJob, actor: User | None) -> dict:
    payload = job.payload_json or {}
    req_ids = payload.get("request_ids") or None

    eligible_statuses = [
        RequestStatus.APPROVED,
        RequestStatus.ADMIN_APPROVED,
        RequestStatus.GENERATION_PENDING,
    ]
    qs = CertificateRequest.objects.select_related("student", "certificate_type").filter(status__in=eligible_statuses)
    if req_ids:
        qs = qs.filter(id__in=req_ids)
    if actor and actor.role == UserRole.FACULTY:
        perm = FacultyPermission.objects.filter(faculty=actor).first()
        if not perm or not perm.can_generate_certificates:
            raise PermissionError("Faculty account lacks certificate generation permission.")
        qs = qs.filter(certificate_type__faculty_can_generate=True)
        if perm.allowed_certificate_type_ids:
            qs = qs.filter(certificate_type_id__in=perm.allowed_certificate_type_ids)
        if perm.allowed_event_ids:
            qs = qs.filter(certificate_type__event_id__in=perm.allowed_event_ids)
        if perm.allowed_departments:
            allowed_depts = [str(d).strip().casefold() for d in perm.allowed_departments if str(d).strip()]
            if allowed_depts:
                qs = qs.annotate(_dept_lower=Lower("student__department")).filter(_dept_lower__in=allowed_depts)

    reqs = list(qs)
    job.total_items = len(reqs)
    job.save(update_fields=["total_items", "updated_at"])

    generated = []
    failed = []
    skipped = []
    for idx, r in enumerate(reqs, start=1):
        if _is_cancelled(job.id):
            return {
                "generated": generated,
                "failed": failed,
                "skipped": skipped,
                "cancelled": True,
            }
        # Enforce admin approval gate when certificate type requires it
        if r.certificate_type.require_admin_approval and r.status == RequestStatus.APPROVED and (not actor or actor.role != UserRole.ADMIN):
            skipped.append({"request_id": str(r.id), "reference_number": r.reference_number, "reason": "Requires administrator approval"})
            job.processed_items = idx
            job.heartbeat_at = timezone.now()
            job.save(update_fields=["processed_items", "heartbeat_at", "updated_at"])
            continue
        try:
            issued = generate_certificate_for_request(r, actor)
            generated.append({"request_id": str(r.id), "certificate_number": issued.certificate_number})
            Notification.objects.create(
                recipient=r.student,
                title="Certificate Issued",
                message=f"Certificate {issued.certificate_number} has been generated. Self-download will become available once enabled by faculty or administration.",
                request_id=str(r.id),
            )
        except Exception as exc:
            logger.warning("Batch PDF generation failed for request %s: %s", r.id, exc)
            failed.append(
                {
                    "request_id": str(r.id),
                    "reference_number": r.reference_number,
                    "error": safe_error_message(exc, "Certificate generation failed validation."),
                }
            )
            record_incident(
                severity="ERROR",
                component="pdf_engine",
                title=f"Certificate PDF generation failed ({r.reference_number})",
                description="Certificate generation encountered an error during processing.",
            )
        job.processed_items = idx
        job.heartbeat_at = timezone.now()
        job.save(update_fields=["processed_items", "heartbeat_at", "updated_at"])

    if actor:
        record_audit(
            action="batch_certificates_generated",
            actor=actor,
            details={"job_id": str(job.id), "generated": len(generated), "failed": len(failed), "skipped": len(skipped)},
        )
    return {"generated": generated, "failed": failed, "skipped": skipped}


def _run_excel_import_job(job: BackgroundJob, actor: User | None) -> dict:
    from apps.masterdata.excel_engine import import_and_discover_fields
    from apps.masterdata.models import MasterWorkbook

    payload = job.payload_json or {}
    workbook_id = payload.get("workbook_id")
    sheet_name = payload.get("sheet_name") or ""
    column_overrides = payload.get("column_overrides") or {}
    student_visible_columns = payload.get("student_visible_columns", None)
    wb = MasterWorkbook.objects.filter(id=workbook_id).first()
    if wb is None:
        raise ValueError("Master workbook not found.")
    summary = import_and_discover_fields(
        wb,
        sheet_name=sheet_name,
        column_overrides=column_overrides,
        actor=actor,
        student_visible_columns=student_visible_columns,
    )
    if actor:
        record_audit(
            action="master_excel_imported_async",
            actor=actor,
            target_type="MasterWorkbook",
            target_id=str(wb.id),
            details={"valid_rows": summary.get("valid_rows", 0), "job_id": str(job.id)},
        )
    return summary


def _run_storage_delete_job(job: BackgroundJob, actor: User | None) -> dict:
    from apps.accounts.storage_backend import private_storage

    payload = job.payload_json or {}
    rel_path = str(payload.get("relative_path") or "").strip().lstrip("/\\")
    if not rel_path or ".." in rel_path.replace("\\", "/").split("/"):
        raise ValueError("Invalid relative storage path for cleanup.")

    deleted = private_storage.delete_bytes(rel_path)
    job.processed_items = 1
    job.save(update_fields=["processed_items", "updated_at"])
    if actor:
        record_audit(
            action="private_storage_object_deleted",
            actor=actor,
            target_type=str(payload.get("source") or "StorageObject"),
            target_id=str(payload.get("source_id") or str(job.id)),
            details={"relative_path": rel_path, "deleted": bool(deleted), "job_id": str(job.id)},
        )
    return {"relative_path": rel_path, "deleted": bool(deleted)}


def execute_job(job_id, worker_id: str = "inline-worker", *, manage_connections: bool = False) -> None:
    """Execute a persistent BackgroundJob with cancellation checks, heartbeats, and bounded retries."""
    if manage_connections:
        close_old_connections()
    now = timezone.now()
    try:
        with transaction.atomic():
            qs = BackgroundJob.objects.filter(id=job_id)
            if connection.features.has_select_for_update:
                qs = qs.select_for_update()
            job = qs.first()
            if not job or job.status == JobStatus.CANCELLED:
                return
            job.status = JobStatus.PROCESSING
            job.attempts += 1
            job.locked_by = worker_id
            job.heartbeat_at = now
            job.error = ""
            job.save(update_fields=["status", "attempts", "locked_by", "heartbeat_at", "error", "updated_at"])

        actor = User.objects.filter(id=job.created_by_id).first() if job.created_by_id else None
        if job.job_type == "BATCH_GENERATE_CERTIFICATES":
            result = _run_batch_generation_job(job, actor)
        elif job.job_type == "EXCEL_IMPORT":
            result = _run_excel_import_job(job, actor)
        elif job.job_type == "STORAGE_DELETE":
            result = _run_storage_delete_job(job, actor)
        else:
            raise ValueError(f"Unsupported job type: {job.job_type}")

        if _is_cancelled(job.id):
            BackgroundJob.objects.filter(id=job.id).update(result_json=result, locked_by="")
            return

        BackgroundJob.objects.filter(id=job.id).update(
            status=JobStatus.COMPLETED,
            result_json=result,
            locked_by="",
            heartbeat_at=timezone.now(),
        )
    except Exception as exc:
        logger.exception("BackgroundJob %s failed (worker=%s)", job_id, worker_id)
        with transaction.atomic():
            job = BackgroundJob.objects.filter(id=job_id).first()
            if not job or job.status == JobStatus.CANCELLED:
                return
            if job.attempts < job.max_attempts:
                delay_sec = min(60, 5 * (2 ** max(0, job.attempts - 1)))
                job.status = JobStatus.RETRYING
                job.next_retry_at = timezone.now() + timedelta(seconds=delay_sec)
            else:
                job.status = JobStatus.FAILED
                record_incident(
                    severity="ERROR",
                    component="worker",
                    title=f"Background job {job.job_type} failed permanently",
                    description=f"Job {job.id} exhausted {job.max_attempts} attempt(s): {type(exc).__name__}: {exc}",
                )
            job.error = f"{type(exc).__name__}: {exc}"
            job.locked_by = ""
            job.save(update_fields=["status", "next_retry_at", "error", "locked_by", "updated_at"])
    finally:
        if manage_connections:
            close_old_connections()


def claim_next_job(worker_id: str) -> BackgroundJob | None:
    """Atomically claim the next due QUEUED or RETRYING job for a dedicated worker."""
    now = timezone.now()
    with transaction.atomic():
        qs = BackgroundJob.objects.filter(status__in=[JobStatus.QUEUED, JobStatus.RETRYING]).order_by("created_at")
        if connection.features.has_select_for_update:
            qs = qs.select_for_update(skip_locked=True) if connection.vendor == "postgresql" else qs.select_for_update()
        for candidate in qs[:10]:
            if candidate.status == JobStatus.RETRYING and candidate.next_retry_at and candidate.next_retry_at > now:
                continue
            candidate.status = JobStatus.PROCESSING
            candidate.locked_by = worker_id
            candidate.heartbeat_at = now
            candidate.save(update_fields=["status", "locked_by", "heartbeat_at", "updated_at"])
            return candidate
    return None


def _dispatch_job(job: BackgroundJob) -> None:
    if _inline_worker_enabled():
        _EXECUTOR.submit(execute_job, str(job.id), "inline-executor", manage_connections=True)


def enqueue_batch_generation(actor_id, request_ids: list[str] | None = None, idempotency_key: str | None = None) -> BackgroundJob:
    """Queue a batch PDF generation job with optional idempotency deduplication."""
    if idempotency_key:
        existing = BackgroundJob.objects.filter(idempotency_key=idempotency_key).first()
        if existing:
            return existing
    try:
        job = BackgroundJob.objects.create(
            job_type="BATCH_GENERATE_CERTIFICATES",
            status=JobStatus.QUEUED,
            idempotency_key=idempotency_key,
            total_items=len(request_ids) if request_ids else 0,
            payload_json={"request_ids": request_ids or []},
            created_by_id=actor_id,
        )
    except IntegrityError:
        if idempotency_key:
            existing = BackgroundJob.objects.filter(idempotency_key=idempotency_key).first()
            if existing:
                return existing
        raise
    _dispatch_job(job)
    return job


def enqueue_excel_import(
    actor_id,
    workbook_id: str,
    sheet_name: str = "",
    column_overrides: dict | None = None,
    student_visible_columns: list[str] | None = None,
    idempotency_key: str | None = None,
) -> BackgroundJob:
    """Queue an institutional Excel import job for non-blocking background execution."""
    if idempotency_key:
        existing = BackgroundJob.objects.filter(idempotency_key=idempotency_key).first()
        if existing:
            return existing
    payload = {
        "workbook_id": str(workbook_id),
        "sheet_name": sheet_name,
        "column_overrides": column_overrides or {},
    }
    if student_visible_columns is not None:
        payload["student_visible_columns"] = list(student_visible_columns)
    job = BackgroundJob.objects.create(
        job_type="EXCEL_IMPORT",
        status=JobStatus.QUEUED,
        idempotency_key=idempotency_key,
        total_items=1,
        payload_json=payload,
        created_by_id=actor_id,
    )
    _dispatch_job(job)
    return job


def retry_failed_job(job: BackgroundJob, actor) -> BackgroundJob:
    """Safely re-queue a FAILED or CANCELLED background job for administrative recovery."""
    with transaction.atomic():
        qs = BackgroundJob.objects.filter(id=job.id)
        if connection.features.has_select_for_update:
            qs = qs.select_for_update()
        locked = qs.first() or job
        if locked.status not in (JobStatus.FAILED, JobStatus.CANCELLED):
            raise ValueError(f"Only FAILED or CANCELLED jobs can be manually retried (current: {locked.status}).")
        if locked.attempts >= locked.max_attempts:
            locked.max_attempts = locked.attempts + 2
        locked.status = JobStatus.QUEUED
        locked.next_retry_at = None
        locked.error = ""
        locked.locked_by = ""
        locked.save(update_fields=["status", "max_attempts", "next_retry_at", "error", "locked_by", "updated_at"])
        record_audit(
            action="background_job_manual_retry",
            actor=actor,
            target_type="BackgroundJob",
            target_id=str(locked.id),
            details={"job_type": locked.job_type, "attempts": locked.attempts, "max_attempts": locked.max_attempts},
        )
    _dispatch_job(locked)
    return locked


def touch_worker_heartbeat(worker_id: str, current_job_id: str = "", processed_delta: int = 0) -> None:
    hb, _ = WorkerHeartbeat.objects.get_or_create(
        worker_id=worker_id,
        defaults={"hostname": socket.gethostname()[:120], "pid": os.getpid()},
    )
    hb.hostname = socket.gethostname()[:120]
    hb.pid = os.getpid()
    hb.current_job_id = current_job_id
    if processed_delta:
        hb.jobs_processed += processed_delta
    hb.save(update_fields=["hostname", "pid", "current_job_id", "jobs_processed", "last_heartbeat"])
