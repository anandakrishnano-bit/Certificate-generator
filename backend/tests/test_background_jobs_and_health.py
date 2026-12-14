"""Tests for persistent BackgroundJob lifecycle, retries, stale recovery, cancellation, metrics, and health."""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.utils import timezone
from rest_framework.test import APIClient

from apps.accounts.models import User, UserRole
from apps.certificates.jobs import claim_next_job, enqueue_batch_generation, execute_job, recover_stale_jobs, touch_worker_heartbeat
from apps.certificates.models import BackgroundJob, JobStatus


@pytest.mark.django_db
def test_background_job_idempotency_cancellation_and_stale_recovery(monkeypatch) -> None:
    monkeypatch.setenv("WORKER_MODE", "external")
    admin = User.objects.create_user(username="job_adm", password="StrongAdm!2026", role=UserRole.ADMIN)

    # 1. Idempotency deduplication
    j1 = enqueue_batch_generation(admin.id, request_ids=[], idempotency_key="batch-key-1")
    j2 = enqueue_batch_generation(admin.id, request_ids=[], idempotency_key="batch-key-1")
    assert j1.id == j2.id
    assert j1.status == JobStatus.QUEUED

    # 2. Cancellation respected by worker execution
    j1.status = JobStatus.CANCELLED
    j1.save(update_fields=["status"])
    execute_job(str(j1.id), worker_id="test-worker")
    j1.refresh_from_db()
    assert j1.status == JobStatus.CANCELLED

    # 3. Stale PROCESSING job past timeout_seconds is recovered to RETRYING
    stale = BackgroundJob.objects.create(
        job_type="BATCH_GENERATE_CERTIFICATES",
        status=JobStatus.PROCESSING,
        attempts=1,
        max_attempts=3,
        timeout_seconds=30,
        heartbeat_at=timezone.now() - timedelta(seconds=120),
        locked_by="dead-worker",
        created_by=admin,
    )
    recovered = recover_stale_jobs()
    assert recovered == 1
    stale.refresh_from_db()
    assert stale.status == JobStatus.RETRYING
    assert stale.locked_by == ""

    # 4. External worker claim & completion
    j3 = enqueue_batch_generation(admin.id, request_ids=[], idempotency_key="batch-key-2")
    claimed = claim_next_job("test-worker-1")
    assert claimed is not None and claimed.id == j3.id
    execute_job(str(claimed.id), worker_id="test-worker-1")
    j3.refresh_from_db()
    assert j3.status == JobStatus.COMPLETED


@pytest.mark.django_db
def test_health_worker_status_metrics_rbac_and_correlation_id(monkeypatch) -> None:
    admin = User.objects.create_user(username="obs_adm", password="StrongAdm!2026", role=UserRole.ADMIN)
    stu = User.objects.create_user(username="obs_stu", password="StrongStu!2026", role=UserRole.STUDENT)

    monkeypatch.setenv("WORKER_MODE", "external")
    anon = APIClient()
    h1 = anon.get("/api/health/")
    assert h1.status_code == 200
    assert h1.json()["worker"] == "worker_unavailable"
    assert h1.json()["ready"] is False
    assert "X-Correlation-ID" in h1

    touch_worker_heartbeat("laptop-worker-1")
    h2 = anon.get("/api/health/")
    assert h2.json()["worker"] == "ok"
    assert h2.json()["ready"] is True

    # Student blocked from /api/admin/system-metrics/
    c_stu = APIClient()
    c_stu.force_authenticate(user=stu)
    assert c_stu.get("/api/admin/system-metrics/").status_code == 403

    # Admin receives structured observability metrics
    c_adm = APIClient()
    c_adm.force_authenticate(user=admin)
    m = c_adm.get("/api/admin/system-metrics/")
    assert m.status_code == 200
    body = m.json()
    assert body["total_requests"] >= 1
    assert "disk" in body and "jobs" in body
