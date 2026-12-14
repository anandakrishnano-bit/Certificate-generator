"""Request correlation IDs, metrics tracking, slow-query monitoring, and storage/disk probes."""

from __future__ import annotations

import logging
import os
import re
import shutil
import threading
import time
import uuid
from collections import deque
from pathlib import Path
from typing import Any

from django.conf import settings
from django.db import connection

logger = logging.getLogger("unicert.observability")
slow_sql_logger = logging.getLogger("unicert.slow_sql")

_SAFE_REQ_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,32}$")
_LOCK = threading.Lock()
_STARTED_AT = time.time()
_METRICS: dict[str, Any] = {
    "total_requests": 0,
    "status_2xx": 0,
    "status_4xx": 0,
    "status_5xx": 0,
    "slow_requests": 0,
    "slow_queries": 0,
    "db_errors": 0,
    "auth_failures": 0,
    "recent_latencies_ms": deque(maxlen=500),
}


def record_auth_failure() -> None:
    with _LOCK:
        _METRICS["auth_failures"] += 1


def record_db_error() -> None:
    with _LOCK:
        _METRICS["db_errors"] += 1


def record_slow_query(duration_ms: float) -> None:
    with _LOCK:
        _METRICS["slow_queries"] += 1
    slow_sql_logger.warning("Slow SQL query detected (%.1f ms)", duration_ms)


def get_disk_health() -> dict[str, Any]:
    """Check free disk space on PRIVATE_STORAGE_ROOT without exposing sensitive host paths."""
    root = Path(settings.PRIVATE_STORAGE_ROOT)
    target = root if root.exists() else root.parent
    try:
        usage = shutil.disk_usage(str(target))
        free_mb = round(usage.free / (1024 * 1024), 1)
        total_mb = round(usage.total / (1024 * 1024), 1)
        used_pct = round(((usage.total - usage.free) / usage.total) * 100, 1) if usage.total else 0.0
        state = "ok"
        if free_mb < 250 or used_pct >= 95.0:
            state = "critical"
        elif free_mb < 1024 or used_pct >= 85.0:
            state = "warning"
        return {"status": state, "free_mb": free_mb, "total_mb": total_mb, "used_percent": used_pct}
    except OSError:
        return {"status": "unknown", "free_mb": None, "total_mb": None, "used_percent": None}


def get_metrics_snapshot() -> dict[str, Any]:
    with _LOCK:
        lats = sorted(_METRICS["recent_latencies_ms"])
        count = len(lats)
        p50 = lats[count // 2] if count else 0.0
        p95 = lats[min(int(count * 0.95), count - 1)] if count else 0.0
        p99 = lats[min(int(count * 0.99), count - 1)] if count else 0.0
        snap = {
            "uptime_seconds": round(time.time() - _STARTED_AT, 1),
            "total_requests": _METRICS["total_requests"],
            "status_2xx": _METRICS["status_2xx"],
            "status_4xx": _METRICS["status_4xx"],
            "status_5xx": _METRICS["status_5xx"],
            "slow_requests": _METRICS["slow_requests"],
            "slow_queries": _METRICS["slow_queries"],
            "db_errors": _METRICS["db_errors"],
            "auth_failures": _METRICS["auth_failures"],
            "latency_ms": {"p50": round(p50, 2), "p95": round(p95, 2), "p99": round(p99, 2), "sample_size": count},
        }
    snap["disk"] = get_disk_health()
    try:
        import psutil  # optional dependency

        proc = psutil.Process(os.getpid())
        snap["process"] = {
            "rss_mb": round(proc.memory_info().rss / (1024 * 1024), 1),
            "cpu_percent": proc.cpu_percent(interval=None),
        }
    except Exception:
        snap["process"] = None
    return snap


class _SlowQueryWrapper:
    def __init__(self, threshold_ms: float):
        self.threshold_ms = threshold_ms

    def __call__(self, execute, sql, params, many, context):
        start = time.monotonic()
        try:
            return execute(sql, params, many, context)
        except Exception:
            record_db_error()
            raise
        finally:
            elapsed_ms = (time.monotonic() - start) * 1000.0
            if elapsed_ms >= self.threshold_ms:
                record_slow_query(elapsed_ms)


class CorrelationAndMetricsMiddleware:
    """Attach correlation IDs, measure request timings, and log slow SQL queries without exposing PII."""

    def __init__(self, get_response):
        self.get_response = get_response
        self.slow_req_ms = float(getattr(settings, "SLOW_REQUEST_MS", 1000))
        self.slow_sql_ms = float(getattr(settings, "SLOW_SQL_MS", 250))

    def __call__(self, request):
        incoming_id = request.META.get("HTTP_X_REQUEST_ID", "").strip()
        cid = incoming_id if _SAFE_REQ_ID_RE.match(incoming_id) else uuid.uuid4().hex[:12]
        request.correlation_id = cid

        start = time.monotonic()
        with connection.execute_wrapper(_SlowQueryWrapper(self.slow_sql_ms)):
            response = self.get_response(request)

        duration_ms = (time.monotonic() - start) * 1000.0
        response["X-Correlation-ID"] = cid

        with _LOCK:
            _METRICS["total_requests"] += 1
            _METRICS["recent_latencies_ms"].append(duration_ms)
            if 200 <= response.status_code < 400:
                _METRICS["status_2xx"] += 1
            elif 400 <= response.status_code < 500:
                _METRICS["status_4xx"] += 1
            elif response.status_code >= 500:
                _METRICS["status_5xx"] += 1
            if duration_ms >= self.slow_req_ms:
                _METRICS["slow_requests"] += 1

        if duration_ms >= self.slow_req_ms:
            logger.warning("Slow HTTP request [%s] %s %s -> %d (%.1f ms)", cid, request.method, request.path, response.status_code, duration_ms)

        return response
