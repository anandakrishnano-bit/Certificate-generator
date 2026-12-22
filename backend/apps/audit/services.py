"""Tamper-evident hash-chained audit logging, external log mirror, verification, and notifications."""

from __future__ import annotations

from contextlib import nullcontext
import hashlib
import ipaddress
import json
import logging
import threading
import time
from pathlib import Path
from typing import Any

from django.conf import settings
from django.db import IntegrityError, OperationalError, connection, transaction

from apps.audit.models import AuditLog, IncidentSeverity, IncidentStatus, Notification, SystemIncident
from apps.audit.observability import record_auth_failure

logger = logging.getLogger("unicert.audit")
_SQLITE_AUDIT_LOCK = threading.Lock()
_MIRROR_LOCK = threading.Lock()

_FORBIDDEN_KEYS = {"password", "token", "secret", "key", "mfa_secret", "sessionid", "csrf"}


def _sanitize_value(val: Any) -> Any:
    if isinstance(val, dict):
        return _sanitize_details(val)
    if isinstance(val, list):
        return [_sanitize_value(v) for v in val]
    return val


def _sanitize_details(details: dict[str, Any] | None) -> dict[str, Any]:
    if not details:
        return {}
    cleaned: dict[str, Any] = {}
    for k, v in details.items():
        if any(bad in str(k).lower() for bad in _FORBIDDEN_KEYS):
            continue
        cleaned[k] = _sanitize_value(v)
    return cleaned


def _valid_ip_or_none(raw: str | None) -> str | None:
    cand = str(raw or "").strip()
    if not cand:
        return None
    try:
        return str(ipaddress.ip_address(cand))
    except ValueError:
        return None


def get_client_ip(request) -> str | None:
    if request is None:
        return None
    remote_addr = _valid_ip_or_none(request.META.get("REMOTE_ADDR"))
    trusted_proxies = set(getattr(settings, "TRUSTED_PROXY_IPS", ["127.0.0.1", "::1"]))
    if remote_addr and remote_addr in trusted_proxies:
        cf_ip = _valid_ip_or_none(request.META.get("HTTP_CF_CONNECTING_IP"))
        if cf_ip and cf_ip not in trusted_proxies:
            return cf_ip
        xff = request.META.get("HTTP_X_FORWARDED_FOR")
        if xff:
            # Walk right-to-left skipping trusted proxy hops so spoofed leftmost values are ignored
            for hop in reversed(xff.split(",")):
                hop_ip = _valid_ip_or_none(hop)
                if hop_ip and hop_ip not in trusted_proxies:
                    return hop_ip
        x_real = _valid_ip_or_none(request.META.get("HTTP_X_REAL_IP"))
        if x_real:
            return x_real
    return remote_addr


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
        with _MIRROR_LOCK:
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

    if not success and any(k in action for k in ("login", "auth", "mfa", "otp", "password_reset")):
        record_auth_failure()

    ip_addr = get_client_ip(request)
    is_sqlite = connection.vendor == "sqlite"
    for attempt in range(8):
        try:
            ctx = _SQLITE_AUDIT_LOCK if is_sqlite else nullcontext()
            with ctx, transaction.atomic():
                qs = AuditLog.objects.order_by("-sequence_num")
                if connection.features.has_select_for_update:
                    qs = qs.select_for_update()
                last = qs.first()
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
                    ip_address=ip_addr,
                    success=success,
                    details=clean_details,
                    prev_hash=prev_hash,
                    entry_hash=entry_hash,
                )
                transaction.on_commit(lambda e=entry: _append_external_mirror(e))
            return entry
        except (IntegrityError, OperationalError):
            if attempt == 7:
                raise
            time.sleep(0.02 * (attempt + 1))
            logger.debug("Retrying audit sequence allocation after concurrent write")


def verify_audit_chain() -> tuple[bool, int, str]:
    """Verify the entire AuditLog SHA-256 hash chain for tampering or gaps without loading all rows into RAM."""
    total = AuditLog.objects.count()
    expected_prev = "0" * 64
    checked = 0
    for idx, e in enumerate(AuditLog.objects.order_by("sequence_num").iterator(chunk_size=1000), start=1):
        checked = idx
        if e.sequence_num != idx:
            return False, total, f"Sequence gap at position {idx} (found {e.sequence_num})."
        if e.prev_hash != expected_prev:
            return False, total, f"Broken prev_hash link at sequence {idx}."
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
            return False, total, f"Hash mismatch (tampered record) at sequence {idx}."
        expected_prev = e.entry_hash
    return True, checked, "Audit hash chain intact."


def notify_student(recipient, title: str, message: str, request_id: str = "") -> Notification:
    return Notification.objects.create(
        recipient=recipient,
        title=title,
        message=message,
        request_id=str(request_id) if request_id else "",
    )


def record_incident(
    *,
    severity: str,
    component: str,
    title: str,
    description: str = "",
    correlation_id: str = "",
) -> SystemIncident | None:
    """Safely record an operational incident without ever leaking secrets or masking caller errors."""
    try:
        from apps.audit.server_ops import redact_log_text

        safe_desc = redact_log_text(description)[:1000]
        return SystemIncident.objects.create(
            severity=severity if severity in IncidentSeverity.values else IncidentSeverity.ERROR,
            component=component[:40],
            status=IncidentStatus.OPEN,
            correlation_id=correlation_id[:40],
            title=title[:160],
            description=safe_desc,
            recovery_history_json=[],
        )
    except Exception as exc:
        logger.debug("Could not persist SystemIncident (%s): %s", title, exc)
        return None


def run_atomic_with_retry(fn, max_attempts: int = 3):
    """Run an idempotent atomic DB callable with bounded backoff on transient deadlock/lock contention."""
    last_exc = None
    for attempt in range(max(1, max_attempts)):
        try:
            with transaction.atomic():
                return fn()
        except OperationalError as exc:
            last_exc = exc
            msg = str(exc).lower()
            is_transient = any(k in msg for k in ("deadlock", "locked", "could not serialize", "try again"))
            if not is_transient or attempt == max_attempts - 1:
                raise
            time.sleep(0.05 * (attempt + 1))
    raise last_exc  # pragma: no cover
