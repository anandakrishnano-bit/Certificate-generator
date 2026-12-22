"""Audit log viewer, hash-chain verification, encrypted backups, and notifications endpoints."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone as dt_timezone
import os
from pathlib import Path
import re

from django.conf import settings
from django.db import connection
from django.http import FileResponse
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.auth_utils import has_recent_reauth, parse_positive_int, parse_strict_bool
from apps.accounts.models import UserRole
from apps.accounts.permissions import IsActivePortalUser, IsAdminRole, IsPrivateLanAdmin
from apps.accounts.storage_backend import private_storage
from apps.audit.backup_service import (
    create_encrypted_portal_backup,
    restore_encrypted_portal_backup,
    verify_encrypted_portal_backup,
)
from apps.audit.models import AuditLog, IncidentStatus, Notification, SystemIncident
from apps.audit.observability import get_disk_health, get_metrics_snapshot
from apps.audit.server_ops import (
    collect_app_services_status,
    collect_server_telemetry,
    execute_server_control,
    read_server_logs,
)
from apps.audit.services import record_audit, record_incident, verify_audit_chain


class NotificationListView(APIView):
    permission_classes = [IsActivePortalUser]

    def get(self, request):
        items = Notification.objects.filter(recipient=request.user)[:30]
        return Response(
            {
                "results": [
                    {
                        "id": str(n.id),
                        "title": n.title,
                        "message": n.message,
                        "request_id": n.request_id,
                        "is_read": n.is_read,
                        "created_at": n.created_at.isoformat(),
                    }
                    for n in items
                ]
            }
        )

    def post(self, request):
        Notification.objects.filter(recipient=request.user, is_read=False).update(is_read=True)
        return Response({"detail": "Marked as read."})


class AdminAuditLogView(APIView):
    permission_classes = [IsAdminRole]

    def get(self, request):
        action_f = request.query_params.get("action", "").strip()
        qs = AuditLog.objects.all()
        if action_f:
            qs = qs.filter(action__icontains=action_f)
        return Response(
            {
                "results": [
                    {
                        "id": str(a.id),
                        "sequence_num": a.sequence_num,
                        "timestamp": a.timestamp.isoformat(),
                        "actor_identifier": a.actor_identifier,
                        "actor_role": a.actor_role,
                        "action": a.action,
                        "target_type": a.target_type,
                        "target_id": a.target_id,
                        "ip_address": a.ip_address,
                        "success": a.success,
                        "entry_hash": a.entry_hash[:16] + "...",
                        "details": a.details,
                    }
                    for a in qs[:200]
                ]
            }
        )


class AdminAuditVerifyView(APIView):
    permission_classes = [IsAdminRole]

    def get(self, request):
        valid, count, message = verify_audit_chain()
        return Response({"valid": valid, "checked_entries": count, "message": message})


_SAFE_BACKUP_FILENAME_RE = re.compile(r"^unicert_backup_\d{8}_\d{6}\.ucbak$")


def _backup_dir() -> Path:
    return Path(settings.PRIVATE_STORAGE_ROOT) / "backups"


def _resolve_safe_backup_path(filename: str) -> Path | None:
    clean_name = str(filename or "").strip()
    if not _SAFE_BACKUP_FILENAME_RE.match(clean_name):
        return None
    bdir = _backup_dir().resolve()
    candidate = (bdir / clean_name).resolve()
    if candidate.parent != bdir or not candidate.is_file():
        return None
    return candidate


class AdminBackupListCreateView(APIView):
    permission_classes = [IsAdminRole]

    def get(self, request):
        bdir = _backup_dir()
        files = []
        total_bytes = 0
        if bdir.exists():
            for p in sorted(bdir.glob("*.ucbak"), key=lambda x: x.stat().st_mtime, reverse=True):
                st = p.stat()
                total_bytes += st.st_size
                files.append(
                    {
                        "filename": p.name,
                        "size_bytes": st.st_size,
                        "size_kb": round(st.st_size / 1024.0, 1),
                        "created_at": datetime.fromtimestamp(st.st_mtime, tz=dt_timezone.utc).isoformat(),
                    }
                )
        return Response(
            {
                "results": files,
                "count": len(files),
                "total_size_bytes": total_bytes,
                "covers": "All database records (workbooks, students, events, types, questions, templates, requests, approvals, certificates, management/faculty accounts & permissions, audit logs) plus all encrypted private storage files.",
            }
        )

    def post(self, request):
        if not has_recent_reauth(request):
            return Response({"detail": "Re-authentication required.", "reauth_required": True}, status=403)
        res = create_encrypted_portal_backup()
        record_audit(
            action="encrypted_backup_created",
            request=request,
            details={"filename": res["filename"], "files": res["file_count"]},
        )
        safe_res = {k: v for k, v in res.items() if k != "path"}
        return Response(safe_res, status=201)


class AdminBackupVerifyView(APIView):
    permission_classes = [IsAdminRole]

    def post(self, request, filename: str):
        path = _resolve_safe_backup_path(filename)
        if path is None:
            return Response({"detail": "Backup archive not found."}, status=status.HTTP_404_NOT_FOUND)
        ver = verify_encrypted_portal_backup(path)
        record_audit(
            action="encrypted_backup_verified",
            request=request,
            success=bool(ver.get("valid")),
            details={"filename": path.name, **ver},
        )
        return Response({"filename": path.name, **ver}, status=status.HTTP_200_OK if ver.get("valid") else status.HTTP_400_BAD_REQUEST)


class AdminBackupDownloadView(APIView):
    permission_classes = [IsAdminRole]

    def get(self, request, filename: str):
        if not has_recent_reauth(request):
            return Response(
                {"detail": "Re-authentication required to download encrypted backup archives.", "reauth_required": True},
                status=status.HTTP_403_FORBIDDEN,
            )
        path = _resolve_safe_backup_path(filename)
        if path is None:
            return Response({"detail": "Backup archive not found."}, status=status.HTTP_404_NOT_FOUND)
        record_audit(action="encrypted_backup_downloaded", request=request, details={"filename": path.name})
        return FileResponse(open(path, "rb"), as_attachment=True, filename=path.name, content_type="application/octet-stream")


class AdminBackupRestoreView(APIView):
    permission_classes = [IsAdminRole]

    def post(self, request, filename: str):
        if not has_recent_reauth(request):
            return Response(
                {"detail": "Elevated re-authentication required to restore server backup.", "reauth_required": True},
                status=status.HTTP_403_FORBIDDEN,
            )
        confirm_phrase = str(request.data.get("confirm_phrase", "")).strip()
        if confirm_phrase != "RESTORE BACKUP":
            return Response(
                {"detail": "Type exact confirmation phrase 'RESTORE BACKUP' to restore server data."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        path = _resolve_safe_backup_path(filename)
        if path is None:
            return Response({"detail": "Backup archive not found."}, status=status.HTTP_404_NOT_FOUND)
        res = restore_encrypted_portal_backup(path, restore_db=True)
        record_audit(
            action="encrypted_backup_restored",
            request=request,
            details={"filename": path.name, "restored_files": res.get("restored_files"), "db_restored": res.get("db_restored")},
        )
        return Response({"filename": path.name, **res})


class AdminBackupClearView(APIView):
    """Separately delete stored .ucbak backup archive(s) without modifying live server data."""

    permission_classes = [IsAdminRole]

    def post(self, request):
        if not has_recent_reauth(request):
            return Response(
                {"detail": "Elevated re-authentication required to clear backups.", "reauth_required": True},
                status=status.HTTP_403_FORBIDDEN,
            )
        confirm_phrase = str(request.data.get("confirm_phrase", "")).strip()
        if confirm_phrase != "CLEAR BACKUPS":
            return Response(
                {"detail": "Type exact confirmation phrase 'CLEAR BACKUPS' to clear backup archives."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        bdir = _backup_dir()
        filename = str(request.data.get("filename", "")).strip()
        try:
            clear_all = parse_strict_bool(request.data.get("clear_all", False), "clear_all")
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        deleted: list[str] = []

        if filename:
            path = _resolve_safe_backup_path(filename)
            if path is None:
                return Response({"detail": "Backup archive not found."}, status=status.HTTP_404_NOT_FOUND)
            path.unlink()
            deleted.append(path.name)
        elif clear_all:
            if bdir.exists():
                for p in sorted(bdir.glob("*.ucbak")):
                    if p.is_file():
                        deleted.append(p.name)
                        p.unlink()
        else:
            return Response({"detail": "Specify 'filename' or 'clear_all': true."}, status=status.HTTP_400_BAD_REQUEST)

        record_audit(
            action="encrypted_backups_cleared",
            request=request,
            details={"deleted_count": len(deleted), "deleted_files": deleted},
        )
        return Response(
            {
                "deleted_count": len(deleted),
                "deleted_files": deleted,
                "detail": f"Cleared {len(deleted)} backup archive(s). Live server data remains intact.",
            }
        )


class AdminSystemMetricsView(APIView):
    """Operational observability metrics for authenticated Administrators online over HTTPS."""

    permission_classes = [IsAdminRole]

    def get(self, request):
        from apps.certificates.models import BackgroundJob, JobStatus, WorkerHeartbeat

        snap = get_metrics_snapshot()
        cutoff = timezone.now() - timedelta(seconds=30)
        active_workers = WorkerHeartbeat.objects.filter(last_heartbeat__gte=cutoff).count()
        snap["worker_mode"] = os.environ.get("WORKER_MODE", "inline").strip().lower()
        snap["active_workers"] = active_workers
        snap["jobs"] = {
            "queued": BackgroundJob.objects.filter(status=JobStatus.QUEUED).count(),
            "processing": BackgroundJob.objects.filter(status=JobStatus.PROCESSING).count(),
            "retrying": BackgroundJob.objects.filter(status=JobStatus.RETRYING).count(),
            "failed": BackgroundJob.objects.filter(status=JobStatus.FAILED).count(),
        }
        return Response(snap)


class AdminServerTelemetryView(APIView):
    """Real-time Linux server hardware, service, network, disk, and process telemetry (Admin LAN-only)."""

    permission_classes = [IsPrivateLanAdmin]

    def get(self, request):
        return Response(collect_server_telemetry())


class AdminServerLogsView(APIView):
    """Redacted live log viewer for system, SSH, app, Nginx, and PostgreSQL logs (Admin LAN-only)."""

    permission_classes = [IsPrivateLanAdmin]

    def get(self, request):
        source = str(request.query_params.get("source", "app")).strip().lower()
        q = str(request.query_params.get("q", "")).strip()
        level = str(request.query_params.get("level", "ALL")).strip().upper()
        lines = parse_positive_int(request.query_params.get("lines"), 100, min_val=10, max_val=500)
        return Response({"source": source, "entries": read_server_logs(source=source, query=q, level=level, lines=lines)})


class AdminServerControlView(APIView):
    """Socket-isolated systemd control endpoint for CMS services & host power (Admin LAN-only + re-auth)."""

    permission_classes = [IsPrivateLanAdmin]

    def post(self, request):
        action = str(request.data.get("action", "")).strip().lower()
        confirm = str(request.data.get("confirm", "")).strip()
        if not has_recent_reauth(request):
            return Response({"detail": "Re-authentication required.", "reauth_required": True}, status=403)
        critical = {"restart_db", "reboot", "poweroff"}
        if action in critical and confirm != "CONFIRM":
            return Response({"detail": "Explicit CONFIRM required for critical server action."}, status=400)
        ok, msg = execute_server_control(action, allow_host_power=True)
        record_audit(
            action=f"server_ops_{action}",
            request=request,
            success=ok,
            details={"message": msg},
        )
        return Response({"ok": ok, "detail": msg}, status=200 if ok else 400)


class AdminAppServiceStatusView(APIView):
    """Online Admin monitoring and re-auth-gated app-service controls (no host SSH/OS exposure)."""

    permission_classes = [IsAdminRole]

    def get(self, request):
        from apps.certificates.models import BackgroundJob, JobStatus, WorkerHeartbeat

        cutoff = timezone.now() - timedelta(seconds=30)
        workers = list(WorkerHeartbeat.objects.all()[:10])
        svc_status = collect_app_services_status()
        return Response(
            {
                **svc_status,
                "worker_mode": os.environ.get("WORKER_MODE", "inline").strip().lower(),
                "active_workers": WorkerHeartbeat.objects.filter(last_heartbeat__gte=cutoff).count(),
                "workers": [
                    {
                        "worker_id": w.worker_id,
                        "online": w.last_heartbeat >= cutoff,
                        "jobs_processed": w.jobs_processed,
                        "current_job_id": w.current_job_id,
                        "last_heartbeat": w.last_heartbeat.isoformat(),
                    }
                    for w in workers
                ],
                "jobs": {
                    "queued": BackgroundJob.objects.filter(status=JobStatus.QUEUED).count(),
                    "processing": BackgroundJob.objects.filter(status=JobStatus.PROCESSING).count(),
                    "retrying": BackgroundJob.objects.filter(status=JobStatus.RETRYING).count(),
                    "failed": BackgroundJob.objects.filter(status=JobStatus.FAILED).count(),
                },
                "disk": get_disk_health(),
            }
        )

    def post(self, request):
        action = str(request.data.get("action", "")).strip().lower()
        allowed_online_actions = {"start_worker", "restart_worker", "restart_web"}
        if action not in allowed_online_actions:
            return Response(
                {"detail": "Only application worker/web controls are permitted remotely; host OS actions remain LAN-only."},
                status=403,
            )
        if not has_recent_reauth(request):
            return Response({"detail": "Re-authentication required.", "reauth_required": True}, status=403)
        ok, msg = execute_server_control(action, allow_host_power=False)
        record_audit(action=f"online_app_service_{action}", request=request, success=ok, details={"message": msg})
        return Response({"ok": ok, "detail": msg}, status=200 if ok else 400)


class AdminIncidentListView(APIView):
    """List persistent active and resolved server/application incidents for Administrators."""

    permission_classes = [IsAdminRole]

    def get(self, request):
        status_f = str(request.query_params.get("status", "")).strip().upper()
        qs = SystemIncident.objects.all()
        if status_f in (IncidentStatus.OPEN, IncidentStatus.RESOLVED):
            qs = qs.filter(status=status_f)
        return Response(
            {
                "results": [
                    {
                        "id": str(i.id),
                        "created_at": i.created_at.isoformat(),
                        "resolved_at": i.resolved_at.isoformat() if i.resolved_at else None,
                        "severity": i.severity,
                        "component": i.component,
                        "status": i.status,
                        "correlation_id": i.correlation_id,
                        "title": i.title,
                        "description": i.description,
                        "recovery_history": i.recovery_history_json,
                    }
                    for i in qs[:100]
                ]
            }
        )


class AdminIncidentResolveView(APIView):
    """Mark an incident resolved and record recovery notes in its audit history."""

    permission_classes = [IsAdminRole]

    def post(self, request, incident_id):
        inc = SystemIncident.objects.filter(id=incident_id).first()
        if not inc:
            return Response({"detail": "Incident not found."}, status=404)
        note = str(request.data.get("note", "Marked resolved by administrator.")).strip()
        inc.status = IncidentStatus.RESOLVED
        inc.resolved_at = timezone.now()
        inc.recovery_history_json = [
            *(inc.recovery_history_json or []),
            {
                "timestamp": timezone.now().isoformat(),
                "actor": getattr(request.user, "username", ""),
                "action": "resolved",
                "outcome": note,
            },
        ]
        inc.save(update_fields=["status", "resolved_at", "recovery_history_json", "updated_at"])
        record_audit(action="system_incident_resolved", request=request, target_type="SystemIncident", target_id=str(inc.id), details={"note": note})
        return Response({"id": str(inc.id), "status": inc.status})


class EventPulseView(APIView):
    """Lightweight sync pulse endpoint returning role-scoped change versions without heavy queries."""

    permission_classes = [IsActivePortalUser]

    def get(self, request):
        from django.db.models import Count, Max, Sum
        from apps.accounts.models import UserRole
        from apps.certificates.models import (
            BackgroundJob,
            CertificateRequest,
            CertificateType,
            JobStatus,
            QuestionDefinition,
        )

        u = request.user
        req_qs = CertificateRequest.objects.all()
        if u.role == UserRole.STUDENT:
            req_qs = req_qs.filter(student=u)
        latest_req = req_qs.aggregate(m=Max("updated_at"))["m"]
        unread_notifs = Notification.objects.filter(recipient=u, is_read=False).count()
        ct_sig = CertificateType.objects.filter(is_enabled=True).aggregate(
            cnt=Count("id"), qsum=Sum("question_version")
        )
        q_active_cnt = QuestionDefinition.objects.filter(
            is_active=True, certificate_type__is_enabled=True
        ).count()

        payload = {
            "server_time": timezone.now().isoformat(),
            "role": u.role,
            "latest_request_ts": latest_req.isoformat() if latest_req else "",
            "unread_notifications": unread_notifs,
            "cert_config_sig": f"{ct_sig['cnt'] or 0}:{ct_sig['qsum'] or 0}:{q_active_cnt}",
        }
        if u.role in (UserRole.FACULTY, UserRole.ADMIN):
            payload["active_jobs"] = BackgroundJob.objects.filter(
                status__in=[JobStatus.QUEUED, JobStatus.PROCESSING, JobStatus.RETRYING]
            ).count()
        if u.role == UserRole.ADMIN:
            payload["open_incidents"] = SystemIncident.objects.filter(status=IncidentStatus.OPEN).count()
            latest_job = BackgroundJob.objects.aggregate(m=Max("updated_at"))["m"]
            payload["latest_job_ts"] = latest_job.isoformat() if latest_job else ""
        return Response(payload)


class HealthCheckView(APIView):
    """Public deployment health/readiness check distinguishing app, DB, worker, storage, and disk."""

    permission_classes = [AllowAny]

    def get(self, request):
        from apps.certificates.models import BackgroundJob, JobStatus, WorkerHeartbeat

        db_ok = False
        try:
            with connection.cursor() as cur:
                cur.execute("SELECT 1")
                db_ok = True
        except Exception:
            db_ok = False

        storage_ok, storage_status = private_storage.health_check()
        disk = get_disk_health()

        worker_mode = os.environ.get("WORKER_MODE", "inline").strip().lower()
        worker_status = "inline_ok" if worker_mode != "external" else "unknown"
        worker_ok = True
        queued_count = 0
        if db_ok:
            try:
                queued_count = BackgroundJob.objects.filter(status__in=[JobStatus.QUEUED, JobStatus.RETRYING]).count()
                if worker_mode == "external":
                    cutoff = timezone.now() - timedelta(seconds=45)
                    alive = WorkerHeartbeat.objects.filter(last_heartbeat__gte=cutoff).exists()
                    worker_ok = alive
                    worker_status = "ok" if alive else "worker_unavailable"
            except Exception:
                worker_ok = False
                worker_status = "error"
        elif worker_mode == "external":
            worker_ok = False

        ready = db_ok and storage_ok and (disk["status"] != "critical") and (worker_ok if worker_mode == "external" else True)
        if db_ok and disk["status"] in ("warning", "critical"):
            if not SystemIncident.objects.filter(component="disk", status=IncidentStatus.OPEN).exists():
                record_incident(
                    severity="CRITICAL" if disk["status"] == "critical" else "WARNING",
                    component="disk",
                    title=f"Storage space {disk['status']} ({disk['used_percent']}% used)",
                    description=f"Free space on storage volume is {disk['free_mb']} MB.",
                )
        if db_ok and worker_mode == "external" and not worker_ok:
            if not SystemIncident.objects.filter(component="worker", status=IncidentStatus.OPEN, title__icontains="unavailable").exists():
                record_incident(
                    severity="CRITICAL",
                    component="worker",
                    title="Background worker heartbeat unavailable",
                    description="No active WorkerHeartbeat observed within the last 45 seconds.",
                )
        is_admin = bool(getattr(request.user, "is_authenticated", False) and getattr(request.user, "role", None) == UserRole.ADMIN)
        payload = {
            "status": "ok" if ready else "degraded",
            "ready": ready,
            "application": "ok",
            "database": "ok" if db_ok else "unavailable",
            "storage": storage_status if is_admin else ("ok" if storage_ok else "unavailable"),
            "worker": worker_status,
            "disk_status": disk["status"],
        }
        if is_admin:
            payload["queued_jobs"] = queued_count
            payload["disk_free_mb"] = disk["free_mb"]
        return Response(
            payload,
            status=200 if (db_ok and storage_ok) else 503,
        )
