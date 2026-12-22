"""Shared authentication, re-authentication, and strict input coercion helpers."""

from __future__ import annotations

from django.utils import timezone


def has_recent_reauth(request, max_age_seconds: int = 300, key: str = "explicit_reauth_at") -> bool:
    """Verify whether the current session completed explicit re-authentication recently."""
    ts = request.session.get(key)
    if not ts:
        return False
    return (timezone.now().timestamp() - float(ts)) <= max_age_seconds


def parse_strict_bool(value, field_name: str = "value") -> bool:
    """Coerce explicit boolean or boolean-string input cleanly without treating 'false' or 0 loosely."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        norm = value.strip().lower()
        if norm in ("true", "1", "yes"):
            return True
        if norm in ("false", "0", "no"):
            return False
    raise ValueError(f"Invalid boolean value for '{field_name}'.")


def parse_positive_int(raw, default: int, *, min_val: int = 1, max_val: int = 1000) -> int:
    """Parse an integer query/body parameter safely within bounds."""
    if raw is None or raw == "":
        return default
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return default
    return max(min_val, min(max_val, val))
