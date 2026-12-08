"""Tamper-evident hash-chained audit logging, external log mirror, verification, and notifications."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from django.conf import settings
from django.db import transaction

from apps.audit.models import AuditLog, Notification

_FORBIDDEN_KEYS = {"password", "token", "secret", "key", "mfa_secret", "sessionid", "csrf"}


def _sanitize_details(details: dict[str, Any] | None) -> dict[str, Any]:
    if not details:
        return {}
    cleaned: dict[str, Any] = {}
    for k, v in details.items():
        if any(bad in k.lower() for bad in _FORBIDDEN_KEYS):
            continue
        cleaned[k] = v
    return cleaned


def get_client_ip(request) -> str | None:
    if request is None:
        return None
    xff = request.META.get("HTTP_X_FORWARDED_FOR")
    if xff:
        return xff.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR")


def compute_entry_hash(
    *,
    sequence_num: int,
    prev_hash: str,
    actor_id: str,
    actor_role: str,
    action: str,
    target_id: str,
    success: bool,
    details: dict[str, Any],
) -> str:
    payload = json.dumps(
        {
            "seq": sequence_num,
            "prev": prev_hash,
            "actor_id": actor_id,
            "actor_role": actor_role,
            "action": action,
            "target_id": target_id,
            "success": success,
            "details": details,
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _append_external_mirror(entry: AuditLog) -> None:
    """Append hash-chained audit record to a separate protected log file outside the database."""
    try:
        log_dir = Path(settings.PRIVATE_STORAGE_ROOT) / "audit_chain"
        log_dir.mkdir(parents=True, exist_ok=True)
        mirror_path = log_dir / "audit_mirror.jsonl"
        line = json.dumps(
            {
                "seq": entry.sequence_num,
                "ts": entry.timestamp.isoformat() if entry.timestamp else "",
                "actor_id": entry.actor_id,
                "actor_role": entry.actor_role,
                "action": entry.action,
                "target_id": entry.target_id,
                "success": entry.success,
                "prev_hash": entry.prev_hash,
                "entry_hash": entry.entry_hash,
            },
            separators=(",", ":"),
        )
        with open(mirror_path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def record_audit(
    *,
    action: str,
    request=None,
    actor=None,
    actor_identifier: str = "",
    target_type: str = "",
    target_id: str = "",
    success: bool = True,
    details: dict[str, Any] | None = None,
) -> AuditLog:
    user = actor if actor is not None else (getattr(request, "user", None) if request else None)
    is_auth = bool(user and getattr(user, "is_authenticated", False))
    actor_id = str(user.id) if is_auth else ""
    actor_role = getattr(user, "role", "") if is_auth else ""
    actor_ident = (
        (getattr(user, "registration_number", "") or getattr(user, "username", "")) if is_auth else actor_identifier
    )
    clean_details = _sanitize_details(details)
    tgt_id = str(target_id) if target_id else ""

    with transaction.atomic():
        last = AuditLog.objects.order_by("-sequence_num").first()
        next_seq = (last.sequence_num + 1) if last else 1
        prev_hash = last.entry_hash if last else ("0" * 64)
        entry_hash = compute_entry_hash(
            sequence_num=next_seq,
            prev_hash=prev_hash,
            actor_id=actor_id,
            actor_role=actor_role,
            action=action,
            target_id=tgt_id,
            success=success,
            details=clean_details,
        )
        entry = AuditLog.objects.create(
            sequence_num=next_seq,
            actor_id=actor_id,
            actor_role=actor_role,
            actor_identifier=actor_ident,
            action=action,
            target_type=target_type,
            target_id=tgt_id,
            ip_address=get_client_ip(request),
            success=success,
            details=clean_details,
            prev_hash=prev_hash,
            entry_hash=entry_hash,
        )
    _append_external_mirror(entry)
    return entry


def verify_audit_chain() -> tuple[bool, int, str]:
    """Verify the entire AuditLog SHA-256 hash chain for tampering or gaps."""
    entries = list(AuditLog.objects.order_by("sequence_num"))
    expected_prev = "0" * 64
    for idx, e in enumerate(entries, start=1):
        if e.sequence_num != idx:
            return False, len(entries), f"Sequence gap at position {idx} (found {e.sequence_num})."
        if e.prev_hash != expected_prev:
            return False, len(entries), f"Broken prev_hash link at sequence {idx}."
        expected_hash = compute_entry_hash(
            sequence_num=e.sequence_num,
            prev_hash=e.prev_hash,
            actor_id=e.actor_id,
            actor_role=e.actor_role,
            action=e.action,
            target_id=e.target_id,
            success=e.success,
            details=e.details or {},
        )
        if e.entry_hash != expected_hash:
            return False, len(entries), f"Hash mismatch (tampered record) at sequence {idx}."
        expected_prev = e.entry_hash
    return True, len(entries), "Audit hash chain intact."


def notify_student(recipient, title: str, message: str, request_id: str = "") -> Notification:
    return Notification.objects.create(
        recipient=recipient,
        title=title,
        message=message,
        request_id=str(request_id) if request_id else "",
    )
