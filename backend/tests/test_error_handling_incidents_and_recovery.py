"""Regression tests for deadlock handling, SystemIncident recording, failed job retry, and idempotency."""

from __future__ import annotations

import pytest
from django.db import DatabaseError, OperationalError
from django.test import override_settings
from django.urls import path
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.test import APIClient
from rest_framework.views import APIView

from apps.accounts.models import User, UserRole
from apps.audit.models import IncidentStatus, SystemIncident
from apps.audit.services import run_atomic_with_retry
from apps.certificates.models import BackgroundJob, CertificateType, JobStatus
from apps.masterdata.models import StudentMasterRecord
from config import urls as root_urls


class _DeadlockView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        raise OperationalError("deadlock detected while updating relation secret_password=do_not_leak")


class _DbDownView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        raise DatabaseError("FATAL: password authentication failed for postgresql://u:pw@host/db")


class _CrashView(APIView):
    permission_classes = [AllowAny]

    def get(self, request):
        raise RuntimeError("/opt/unicert/private_storage/internal_secret.key exploded")


urlpatterns = [
    *root_urls.urlpatterns[:-1],
    path("api/test-deadlock/", _DeadlockView.as_view()),
    path("api/test-db-down/", _DbDownView.as_view()),
    path("api/test-crash/", _CrashView.as_view()),
    root_urls.urlpatterns[-1],
]


@pytest.mark.django_db
@override_settings(ROOT_URLCONF=__name__)
def test_exception_sanitization_deadlock_and_incident_recording() -> None:
    anon = APIClient()

    r_dead = anon.get("/api/test-deadlock/")
    assert r_dead.status_code == 409
    assert r_dead.json()["code"] == "db_deadlock"
    assert r_dead.json()["retryable"] is True
    assert "secret_password" not in r_dead.content.decode()
    assert "X-Correlation-ID" in r_dead

    r_db = anon.get("/api/test-db-down/")
    assert r_db.status_code == 503
    assert r_db.json()["code"] == "database_unavailable"
    assert "postgresql://" not in r_db.content.decode()

    r_crash = anon.get("/api/test-crash/")
    assert r_crash.status_code == 500
    assert r_crash.json()["code"] == "internal_error"
    assert r_crash.json()["outcome"] == "unknown"
    assert "/opt/unicert" not in r_crash.content.decode()
    assert SystemIncident.objects.filter(status=IncidentStatus.OPEN).count() >= 3


@pytest.mark.django_db
def test_atomic_deadlock_retry_and_failed_job_recovery_and_idempotency(monkeypatch) -> None:
    monkeypatch.setenv("WORKER_MODE", "external")
    attempts = {"n": 0}

    def _flaky_op():
        attempts["n"] += 1
        if attempts["n"] < 2:
            raise OperationalError("deadlock detected")
        return "committed"

    assert run_atomic_with_retry(_flaky_op, max_attempts=3) == "committed"
    assert attempts["n"] == 2

    from tests.helpers import create_mfa_admin
    admin, _ = create_mfa_admin(username="rec_adm", password="StrongAdm!2026")
    stu = User.objects.create_user(username="rec_stu", registration_number="rec_stu", password="StrongStu!2026", role=UserRole.STUDENT, department="CSE")
    StudentMasterRecord.objects.create(registration_number="rec_stu", full_name="Retry Student", department="CSE")
    ct = CertificateType.objects.create(name="Retry Test Cert", category="Academic")

    # Idempotency-Key deduplicates retried student submission
    c_stu = APIClient()
    c_stu.force_authenticate(user=stu)
    s1 = c_stu.post(
        "/api/student/requests/",
        {"certificate_type_id": str(ct.id), "answers": []},
        format="json",
        HTTP_IDEMPOTENCY_KEY="req-idem-xyz",
    )
    s2 = c_stu.post(
        "/api/student/requests/",
        {"certificate_type_id": str(ct.id), "answers": []},
        format="json",
        HTTP_IDEMPOTENCY_KEY="req-idem-xyz",
    )
    assert s1.status_code == 201 and s2.status_code == 200
    assert s1.json()["request"]["id"] == s2.json()["request"]["id"]
    assert s2.json()["idempotent_replay"] is True

    # Student blocked from server-ops and admin jobs
    assert c_stu.get("/api/admin/jobs/").status_code == 403
    assert c_stu.get("/api/admin/server-ops/incidents/").status_code == 403

    # Failed job manual recovery + incident resolve
    failed_job = BackgroundJob.objects.create(
        job_type="BATCH_GENERATE_CERTIFICATES",
        status=JobStatus.FAILED,
        attempts=3,
        max_attempts=3,
        error="Simulated PDF error",
        created_by=admin,
    )
    inc = SystemIncident.objects.create(
        severity="ERROR",
        component="worker",
        title="Simulated batch failure",
        description="Test incident",
    )
    c_adm = APIClient()
    c_adm.force_authenticate(user=admin)
    jlist = c_adm.get("/api/admin/jobs/").json()["results"]
    assert any(j["id"] == str(failed_job.id) for j in jlist)

    retried = c_adm.post(f"/api/admin/jobs/{failed_job.id}/retry/")
    assert retried.status_code == 200
    assert retried.json()["status"] == JobStatus.QUEUED
    assert retried.json()["max_attempts"] == 5

    res_inc = c_adm.post(f"/api/admin/server-ops/incidents/{inc.id}/resolve/", {"note": "Recovered via test"}, format="json")
    assert res_inc.status_code == 200
    assert res_inc.json()["status"] == IncidentStatus.RESOLVED
