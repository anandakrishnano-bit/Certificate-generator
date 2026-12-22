"""Centralized DRF exception handler with correlation IDs, deadlock classification, and zero secret/trace leakage."""

from __future__ import annotations

import binascii
import json
import logging
import re
import uuid

from django.core.exceptions import PermissionDenied, RequestDataTooBig, ValidationError as DjangoValidationError
from django.db import DatabaseError, IntegrityError, OperationalError
from django.http import Http404
from rest_framework import status
from rest_framework.exceptions import APIException
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_default_exception_handler

from apps.audit.observability import record_db_error
from apps.audit.services import record_incident

logger = logging.getLogger("unicert.exceptions")

_INTERNAL_LEAK_RE = re.compile(
    r"(traceback\s*\(|file\s+\"|sqlstate|psycopg|operationalerror|integrityerror|attributeerror|typeerror|keyerror|runtimeerror|secret_key|master_key|fernet|otpauth://|/opt/|/var/lib/|/home/|/etc/|/tmp/|/usr/|/app/|s3://|botocore|clienterror|nosuchkey|pikepdf|openpyxl|pymupdf|[a-z]:\\|postgresql://|sqlite://|-----begin )",
    re.IGNORECASE,
)


class ControlledUserError(ValueError):
    """Domain validation error whose message is explicitly safe for end-user display."""


def safe_error_message(exc: Exception, fallback: str = "Unable to process request. Please check your input and try again.") -> str:
    """Return a clean user-facing validation message only for controlled ValueErrors, never raw internal traces or secrets."""
    if not isinstance(exc, ValueError) or isinstance(exc, (json.JSONDecodeError, UnicodeDecodeError, binascii.Error)):
        return fallback
    msg = str(exc).strip()
    if not msg or len(msg) > 280 or _INTERNAL_LEAK_RE.search(msg):
        return fallback
    return msg


def _sanitize_payload(val):
    if isinstance(val, str):
        return "Submitted data could not be processed. Please check your input." if _INTERNAL_LEAK_RE.search(val) else val
    if isinstance(val, list):
        return [_sanitize_payload(v) for v in val]
    if isinstance(val, dict):
        return {k: _sanitize_payload(v) for k, v in val.items()}
    return val


def _get_correlation_id(context: dict) -> str:
    request = context.get("request")
    if request is not None:
        cid = getattr(request, "correlation_id", None)
        if cid:
            return str(cid)
    return uuid.uuid4().hex[:12]


def _is_deadlock_error(exc: Exception) -> bool:
    msg = f"{type(exc).__name__} {exc}".lower()
    return any(k in msg for k in ("deadlock", "could not serialize access", "database table is locked", "database is locked"))


def unicert_exception_handler(exc: Exception, context: dict) -> Response:
    """Handle all API exceptions uniformly, recording incidents and returning safe, actionable JSON."""
    cid = _get_correlation_id(context)
    request = context.get("request")
    path = getattr(request, "path", "") if request is not None else ""
    method = getattr(request, "method", "") if request is not None else ""

    from apps.accounts.permissions import PortalSecurityGateException

    if isinstance(exc, PortalSecurityGateException):
        data = dict(exc.payload)
        data.setdefault("correlation_id", cid)
        data.setdefault("outcome", "failed")
        return Response(data, status=exc.status_code, headers={"X-Correlation-ID": cid})

    response = drf_default_exception_handler(exc, context)
    if response is not None:
        raw_data = response.data if isinstance(response.data, dict) else {"detail": response.data}
        data = _sanitize_payload(raw_data)
        data.setdefault("correlation_id", cid)
        data.setdefault("outcome", "failed")
        if isinstance(exc, APIException):
            data.setdefault("code", getattr(exc, "default_code", "api_error"))
        response.data = data
        response["X-Correlation-ID"] = cid
        if response.status_code >= 500:
            logger.error("API 5xx [%s] %s %s: %s", cid, method, path, exc.__class__.__name__, exc_info=exc)
            record_incident(
                severity="ERROR",
                component="web",
                title=f"HTTP {response.status_code} on {method} {path}",
                description=f"Handled API server error ({exc.__class__.__name__}).",
                correlation_id=cid,
            )
            response.data = {
                "detail": "Unable to complete request. Please try again later.",
                "code": "internal_error",
                "outcome": "failed",
                "correlation_id": cid,
            }
        return response

    if isinstance(exc, Http404):
        return Response(
            {"detail": "Requested record or resource was not found.", "code": "not_found", "outcome": "failed", "correlation_id": cid},
            status=status.HTTP_404_NOT_FOUND,
            headers={"X-Correlation-ID": cid},
        )

    if isinstance(exc, PermissionDenied):
        return Response(
            {"detail": "You do not have permission to perform this action.", "code": "permission_denied", "outcome": "failed", "correlation_id": cid},
            status=status.HTTP_403_FORBIDDEN,
            headers={"X-Correlation-ID": cid},
        )

    if isinstance(exc, RequestDataTooBig):
        return Response(
            {"detail": "Uploaded payload exceeds the maximum allowed 15 MB size limit.", "code": "payload_too_large", "outcome": "failed", "correlation_id": cid},
            status=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            headers={"X-Correlation-ID": cid},
        )

    if isinstance(exc, DjangoValidationError):
        return Response(
            {"detail": "Submitted data failed server validation.", "code": "validation_error", "outcome": "failed", "correlation_id": cid},
            status=status.HTTP_400_BAD_REQUEST,
            headers={"X-Correlation-ID": cid},
        )

    if isinstance(exc, IntegrityError):
        logger.warning("Database integrity conflict [%s] %s %s", cid, method, path, exc_info=exc)
        return Response(
            {
                "detail": "This operation conflicts with an existing record or constraint and was rolled back.",
                "code": "conflict",
                "outcome": "failed",
                "next_step": "Refresh the page to check current state before trying again.",
                "correlation_id": cid,
            },
            status=status.HTTP_409_CONFLICT,
            headers={"X-Correlation-ID": cid},
        )

    if isinstance(exc, OperationalError) and _is_deadlock_error(exc):
        record_db_error()
        logger.warning("Database deadlock/lock conflict [%s] %s %s", cid, method, path, exc_info=exc)
        record_incident(
            severity="WARNING",
            component="database",
            title=f"Deadlock/lock contention on {method} {path}",
            description="A concurrent database transaction conflicted and was safely rolled back.",
            correlation_id=cid,
        )
        return Response(
            {
                "detail": "A concurrent update conflicted in the database. No partial changes were saved; please retry.",
                "code": "db_deadlock",
                "outcome": "failed",
                "retryable": True,
                "correlation_id": cid,
            },
            status=status.HTTP_409_CONFLICT,
            headers={"X-Correlation-ID": cid},
        )

    if isinstance(exc, DatabaseError):
        record_db_error()
        logger.error("Database error [%s] %s %s", cid, method, path, exc_info=exc)
        record_incident(
            severity="CRITICAL",
            component="database",
            title=f"Database error on {method} {path}",
            description=f"{exc.__class__.__name__} during database operation; incomplete transaction rolled back.",
            correlation_id=cid,
        )
        return Response(
            {
                "detail": "The database service is temporarily unavailable. Incomplete changes were rolled back safely.",
                "code": "database_unavailable",
                "outcome": "failed",
                "retryable": True,
                "correlation_id": cid,
            },
            status=status.HTTP_503_SERVICE_UNAVAILABLE,
            headers={"X-Correlation-ID": cid},
        )

    logger.exception("Unhandled server exception [%s] %s %s", cid, method, path)
    record_incident(
        severity="ERROR",
        component="web",
        title=f"Unhandled {exc.__class__.__name__} on {method} {path}",
        description="Unexpected backend exception caught by centralized handler.",
        correlation_id=cid,
    )
    return Response(
        {
            "detail": "Unable to complete request. Please try again later.",
            "code": "internal_error",
            "outcome": "unknown",
            "correlation_id": cid,
        },
        status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        headers={"X-Correlation-ID": cid},
    )
