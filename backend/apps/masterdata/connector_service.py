"""Cloud-side client & access-control enforcement for the Administrator's Local Connector."""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
import unicodedata
import urllib.error
import urllib.request
from typing import Any

from django.db.models.functions import Lower
from django.utils import timezone

from apps.accounts.crypto_utils import decrypt_text
from apps.accounts.models import FacultyPermission, User, UserRole
from apps.masterdata.models import (
    CertificateField,
    ConnectorDevice,
    LocalConnectorConfig,
    StudentMasterRecord,
)


def _norm_name(val: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", str(val or "")).split()).casefold()


def get_connector_config() -> LocalConnectorConfig:
    cfg = LocalConnectorConfig.objects.first()
    if cfg is None:
        cfg = LocalConnectorConfig.objects.create(is_enabled=False, max_batch_size=500)
    return cfg


def _sign_headers(device: ConnectorDevice, method: str, path: str, body_bytes: bytes) -> dict[str, str]:
    secret = decrypt_text(device.shared_secret_enc, f"connector:{device.device_id}")
    ts = str(int(time.time()))
    nonce = secrets.token_hex(16)
    body_hash = hashlib.sha256(body_bytes).hexdigest()
    canonical = f"{method.upper()}:{path}:{ts}:{nonce}:{body_hash}".encode("utf-8")
    sig = hmac.new(secret.encode("utf-8"), canonical, hashlib.sha256).hexdigest()
    return {
        "Content-Type": "application/json",
        "X-Device-Id": device.device_id,
        "X-Timestamp": ts,
        "X-Nonce": nonce,
        "X-Signature": sig,
    }


def call_local_connector(
    method: str,
    path: str,
    payload: dict[str, Any] | None = None,
    timeout: float = 5.0,
) -> dict[str, Any]:
    """Send an authenticated, scoped request to the Administrator's local connector."""
    cfg = get_connector_config()
    if not cfg.is_enabled:
        return {"available": False, "disabled": True, "error": "Local connector is disabled."}

    device = ConnectorDevice.objects.filter(is_active=True).order_by("-created_at").first()
    if not cfg.connector_url or not device:
        cfg.last_status = "UNCONFIGURED"
        cfg.last_error = "Connector URL or active device not configured."
        cfg.save(update_fields=["last_status", "last_error", "updated_at"])
        return {"available": False, "error": cfg.last_error}

    url = cfg.connector_url.rstrip("/") + path
    body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else b""
    headers = _sign_headers(device, method, path, body_bytes)
    req = urllib.request.Request(url, data=body_bytes if method.upper() != "GET" else None, headers=headers, method=method.upper())

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            data = json.loads(raw) if raw else {}
            now = timezone.now()
            cfg.last_heartbeat_at = now
            cfg.last_status = "CONNECTED"
            cfg.last_error = ""
            cfg.save(update_fields=["last_heartbeat_at", "last_status", "last_error", "updated_at"])
            device.last_seen_at = now
            device.save(update_fields=["last_seen_at"])
            return {"available": True, "data": data}
    except urllib.error.HTTPError as exc:
        err_msg = f"Connector HTTP {exc.code}"
        try:
            err_body = json.loads(exc.read().decode("utf-8"))
            if err_body.get("detail"):
                err_msg = err_body["detail"]
        except Exception:
            pass
        cfg.last_status = "ERROR"
        cfg.last_error = err_msg
        cfg.save(update_fields=["last_status", "last_error", "updated_at"])
        return {"available": False, "error": err_msg, "http_status": exc.code}
    except Exception as exc:
        cfg.last_status = "DISCONNECTED"
        cfg.last_error = f"Connector unavailable: {type(exc).__name__}"
        cfg.save(update_fields=["last_status", "last_error", "updated_at"])
        return {"available": False, "error": "Official record verification is temporarily unavailable (administrator connector offline)."}


def get_permitted_field_keys_for_user(user: User) -> list[str]:
    """Return the exact list of CertificateField keys this user is permitted to view."""
    if user.role == UserRole.ADMIN:
        return list(CertificateField.objects.filter(is_enabled=True).values_list("key", flat=True))
    qs = CertificateField.objects.filter(is_enabled=True, visible_to_faculty=True)
    all_keys = list(qs.values_list("key", flat=True))
    try:
        fp = user.faculty_permissions
    except FacultyPermission.DoesNotExist:
        return []
    if fp.allowed_view_field_keys:
        allowed_set = set(fp.allowed_view_field_keys)
        return [k for k in all_keys if k in allowed_set]
    return all_keys


def fetch_official_records_for_user(
    user: User,
    register_numbers: list[str],
    requested_fields: list[str] | None = None,
) -> dict[str, Any]:
    """Fetch official records for specific register numbers, enforcing connector & per-field RBAC."""
    cfg = get_connector_config()
    permitted_keys = get_permitted_field_keys_for_user(user)
    if requested_fields:
        permitted_set = set(permitted_keys)
        effective_fields = [k for k in requested_fields if k in permitted_set]
    else:
        effective_fields = permitted_keys

    max_batch = cfg.max_batch_size
    if user.role == UserRole.FACULTY:
        fp = getattr(user, "faculty_permissions", None)
        if fp:
            max_batch = min(max_batch, fp.max_batch_size or max_batch)

    cleaned_regs = [str(r).strip() for r in register_numbers if str(r).strip()]
    if len(cleaned_regs) > max_batch:
        raise ValueError(f"Requested {len(cleaned_regs)} records exceeds maximum allowed batch size ({max_batch}).")

    if cfg.is_enabled:
        res = call_local_connector(
            "POST",
            "/v1/lookup",
            {"register_numbers": cleaned_regs, "allowed_fields": effective_fields},
        )
        if not res["available"]:
            return {
                "available": False,
                "source": "local_connector",
                "error": res.get("error", "Local connector unavailable."),
                "records": {},
                "missing": cleaned_regs,
                "duplicates": [],
                "permitted_fields": effective_fields,
            }
        data = res["data"]
        return {
            "available": True,
            "source": "local_connector",
            "records": data.get("records", {}),
            "missing": data.get("missing", []),
            "duplicates": data.get("duplicates", []),
            "permitted_fields": effective_fields,
        }

    # Operational private database fallback when local connector is not enabled
    field_objs = list(CertificateField.objects.filter(key__in=effective_fields, is_enabled=True))
    field_by_key = {f.key: f for f in field_objs}

    cleaned_lower = [r.casefold() for r in cleaned_regs]
    recs = StudentMasterRecord.objects.annotate(_reg_l=Lower("registration_number")).filter(_reg_l__in=cleaned_lower)
    rec_map = {r.registration_number.casefold(): r for r in recs}

    records_out: dict[str, dict[str, Any]] = {}
    missing: list[str] = []
    for reg in cleaned_regs:
        rec = rec_map.get(reg.casefold())
        if not rec:
            missing.append(reg)
            continue
        vals: dict[str, str] = {}
        for k in effective_fields:
            f = field_by_key.get(k)
            if not f:
                continue
            v = rec.values_by_field_id.get(str(f.id), "")
            if not v and k == "STUDENT_NAME":
                v = rec.full_name
            elif not v and k == "REGISTER_NUMBER":
                v = rec.registration_number
            elif not v and k == "DEPARTMENT":
                v = rec.department
            elif not v and k == "STUDENT_EMAIL":
                v = rec.email
            vals[k] = v
        records_out[reg] = {
            "status": "FOUND",
            "register_number": rec.registration_number,
            "is_archived": rec.is_archived,
            "batch_label": rec.batch_label,
            "graduation_year": rec.graduation_year,
            "fields": vals,
        }

    return {
        "available": True,
        "source": "private_operational_db",
        "records": records_out,
        "missing": missing,
        "duplicates": [],
        "permitted_fields": effective_fields,
    }


def verify_student_via_official_source(register_number: str, full_name: str) -> dict[str, Any]:
    """Restricted student identity lookup against local connector (if enabled) or active Master Data only."""
    reg = str(register_number or "").strip()
    name_norm = _norm_name(full_name)
    if not reg or not name_norm:
        return {"matched": False, "available": True}

    cfg = get_connector_config()
    if cfg.is_enabled:
        res = call_local_connector("POST", "/v1/verify-student", {"register_number": reg, "full_name": full_name})
        if not res["available"]:
            return {"matched": False, "available": False, "error": res.get("error", "Verification service unavailable.")}
        data = res["data"]
        data["available"] = True
        return data

    # Exact register number lookup against non-archived StudentMasterRecord only
    rec = StudentMasterRecord.objects.filter(registration_number__iexact=reg, is_archived=False).first()
    if not rec or not rec.is_valid:
        return {"matched": False, "available": True}
    if _norm_name(rec.full_name) != name_norm:
        return {"matched": False, "available": True}

    return {
        "matched": True,
        "available": True,
        "register_number": rec.registration_number,
        "full_name": rec.full_name,
        "department": rec.department,
        "email": rec.email,
        "batch_label": rec.batch_label,
        "graduation_year": rec.graduation_year,
        "mobile": "",
    }
