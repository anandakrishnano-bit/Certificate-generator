"""Tamper-evident hash-chained AuditLog and in-portal Notification models."""

from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models


class AuditLog(models.Model):
    """Append-only, SHA-256 hash-chained security and workflow audit record."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    sequence_num = models.PositiveBigIntegerField(unique=True, db_index=True, default=0)
    timestamp = models.DateTimeField(auto_now_add=True, db_index=True)
    actor_id = models.CharField(max_length=64, blank=True, default="", db_index=True)
    actor_role = models.CharField(max_length=24, blank=True, default="")
    actor_identifier = models.CharField(max_length=128, blank=True, default="")
    action = models.CharField(max_length=80, db_index=True)
    target_type = models.CharField(max_length=64, blank=True, default="")
    target_id = models.CharField(max_length=64, blank=True, default="")
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    success = models.BooleanField(default=True)
    details = models.JSONField(default=dict, blank=True)
    prev_hash = models.CharField(max_length=64, blank=True, default="")
    entry_hash = models.CharField(max_length=64, blank=True, default="", db_index=True)

    class Meta:
        ordering = ["-sequence_num", "-timestamp"]

    def save(self, *args, **kwargs):
        if not self._state.adding:
            raise PermissionError("AuditLog entries are immutable and cannot be modified.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionError("AuditLog entries cannot be deleted.")


class Notification(models.Model):
    """In-portal notification delivered to students on request lifecycle events."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    recipient = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="notifications",
    )
    title = models.CharField(max_length=160)
    message = models.TextField()
    request_id = models.CharField(max_length=64, blank=True, default="")
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]


class IncidentSeverity(models.TextChoices):
    INFO = "INFO", "Info"
    WARNING = "WARNING", "Warning"
    ERROR = "ERROR", "Error"
    CRITICAL = "CRITICAL", "Critical"


class IncidentStatus(models.TextChoices):
    OPEN = "OPEN", "Open"
    RESOLVED = "RESOLVED", "Resolved"


class SystemIncident(models.Model):
    """Persistent operational incident log for server, DB, worker, and job failures."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)
    resolved_at = models.DateTimeField(null=True, blank=True)
    severity = models.CharField(max_length=16, choices=IncidentSeverity.choices, default=IncidentSeverity.ERROR, db_index=True)
    component = models.CharField(max_length=40, db_index=True)
    status = models.CharField(max_length=16, choices=IncidentStatus.choices, default=IncidentStatus.OPEN, db_index=True)
    correlation_id = models.CharField(max_length=40, blank=True, default="")
    title = models.CharField(max_length=160)
    description = models.TextField(blank=True, default="")
    recovery_history_json = models.JSONField(default=list, blank=True)

    class Meta:
        ordering = ["-created_at"]
