"""Audit log viewer, hash-chain verification, encrypted backups, and notifications endpoints."""

from __future__ import annotations

from pathlib import Path

from django.conf import settings
from django.db import connection
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import IsActivePortalUser, IsAdminRole
from apps.accounts.storage_backend import private_storage
from apps.accounts.views import has_recent_reauth
from apps.audit.backup_service import create_encrypted_portal_backup, verify_encrypted_portal_backup
from apps.audit.models import AuditLog, Notification
from apps.audit.services import record_audit, verify_audit_chain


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


class AdminBackupListCreateView(APIView):
    permission_classes = [IsAdminRole]

    def get(self, request):
        bdir = Path(settings.PRIVATE_STORAGE_ROOT) / "backups"
        files = []
        if bdir.exists():
            for p in sorted(bdir.glob("*.ucbak"), key=lambda x: x.stat().st_mtime, reverse=True):
                files.append({"filename": p.name, "size_bytes": p.stat().st_size})
        return Response({"results": files})

    def post(self, request):
        if not has_recent_reauth(request):
            return Response({"detail": "Re-authentication required.", "reauth_required": True}, status=403)
        res = create_encrypted_portal_backup()
        record_audit(action="encrypted_backup_created", request=request, details={"filename": res["filename"], "files": res["file_count"]})
        return Response(res, status=201)


class HealthCheckView(APIView):
    """Public deployment health check verifying DB connectivity and storage without leaking secrets."""

    permission_classes = [AllowAny]

    def get(self, request):
        db_ok = False
        try:
            with connection.cursor() as cur:
                cur.execute("SELECT 1")
                db_ok = True
        except Exception:
            db_ok = False

        storage_ok, storage_status = private_storage.health_check()
        healthy = db_ok and storage_ok
        return Response(
            {
                "status": "ok" if healthy else "degraded",
                "database": "ok" if db_ok else "error",
                "storage": storage_status,
            },
            status=200 if healthy else 503,
        )
