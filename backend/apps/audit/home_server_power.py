"""Isolated, optional, read-only laptop AC and battery telemetry reader for the Toshiba home server.

Reads directly from Linux sysfs (`/sys/class/power_supply/`) without shell commands,
sudo elevation, desktop packages, or external hardware dependencies. Safely disables
itself in university production deployments (unless explicitly enabled) and returns
non-fatal `supported=False` payloads on hosts without laptop power-supply hardware.
"""

from __future__ import annotations

import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from django.conf import settings

DEFAULT_SYSFS_POWER_SUPPLY = Path("/sys/class/power_supply")

_ADAPTER_TYPES = frozenset(
    {"mains", "usb", "usb_dcp", "usb_cdp", "usb_aca", "usb_c", "usb_pd", "usb_pd_drp", "wireless"}
)

_CACHE_LOCK = threading.Lock()
_POWER_CACHE: dict[str, Any] = {"ts": 0.0, "payload": None}
_CACHE_TTL_SECONDS = 3.0

_ALERT_LOCK = threading.Lock()
_LATCED_THRESHOLDS: set[int] = set()


def reset_power_monitor_state() -> None:
    """Clear in-memory telemetry cache and low-battery threshold latches (for tests)."""
    with _CACHE_LOCK:
        _POWER_CACHE["ts"] = 0.0
        _POWER_CACHE["payload"] = None
    with _ALERT_LOCK:
        _LATCED_THRESHOLDS.clear()


def is_power_monitor_enabled() -> bool:
    """Determine whether optional laptop power telemetry is active for this environment."""
    raw = str(
        getattr(settings, "ENABLE_LAPTOP_POWER_MONITOR", os.environ.get("ENABLE_LAPTOP_POWER_MONITOR", "auto"))
        or "auto"
    ).strip().lower()
    if raw in {"0", "false", "no", "off", "disabled"}:
        return False
    if raw in {"1", "true", "yes", "on", "enabled"}:
        return True
    env_label = str(getattr(settings, "ENVIRONMENT_LABEL", "PRODUCTION") or "PRODUCTION").strip().upper()
    return env_label != "PRODUCTION"


def _read_sysfs_str(path: Path) -> str | None:
    try:
        if not path.is_file():
            return None
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return None


def _read_sysfs_int(path: Path) -> int | None:
    raw = _read_sysfs_str(path)
    if raw is None or raw == "":
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def _normalize_battery_status(raw_status: str | None) -> tuple[str, str]:
    key = (raw_status or "").strip().lower().replace(" ", "_")
    mapping = {
        "charging": ("charging", "Charging"),
        "discharging": ("discharging", "Discharging"),
        "full": ("full", "Fully Charged"),
        "not_charging": ("not_charging", "Not Charging"),
        "unknown": ("unknown", "Unknown"),
    }
    return mapping.get(key, ("unknown", raw_status.strip() if raw_status else "Unknown"))


def _classify_health(health_pct: float | None) -> str:
    if health_pct is None:
        return "unknown"
    if health_pct >= 80.0:
        return "good"
    if health_pct >= 50.0:
        return "fair"
    return "degraded"


def _evaluate_low_battery_alerts(
    *,
    power_mode: str,
    status_norm: str,
    percentage: int | None,
    ac_connected: bool | None,
) -> dict[str, Any]:
    """Compute non-repeating 25% and 10% low-battery warnings with recharge hysteresis."""
    on_battery = power_mode == "battery" or (ac_connected is not True and status_norm == "discharging")
    newly_triggered: int | None = None

    with _ALERT_LOCK:
        # Reset latched thresholds once AC reconnects or charge climbs with 5% hysteresis.
        if ac_connected is True or (percentage is not None and percentage > 30):
            _LATCED_THRESHOLDS.discard(25)
        if ac_connected is True or (percentage is not None and percentage > 15):
            _LATCED_THRESHOLDS.discard(10)

        active_threshold: int | None = None
        level = "none"
        message = ""

        if on_battery and percentage is not None:
            if percentage <= 10:
                active_threshold = 10
                level = "critical_10"
                message = f"Critical low battery ({percentage}%): connect AC adapter promptly to prevent unexpected power loss."
                if 10 not in _LATCED_THRESHOLDS:
                    _LATCED_THRESHOLDS.add(10)
                    _LATCED_THRESHOLDS.add(25)
                    newly_triggered = 10
            elif percentage <= 25:
                active_threshold = 25
                level = "low_25"
                message = f"Low battery warning ({percentage}%): laptop server is running on battery at or below 25%."
                if 25 not in _LATCED_THRESHOLDS:
                    _LATCED_THRESHOLDS.add(25)
                    newly_triggered = 25

        latched = sorted(_LATCED_THRESHOLDS)

    return {
        "active": level != "none",
        "level": level,
        "threshold": active_threshold,
        "newly_triggered_threshold": newly_triggered,
        "latched_thresholds": latched,
        "message": message,
    }


def _parse_adapter_device(dev_dir: Path) -> dict[str, Any]:
    online_raw = _read_sysfs_int(dev_dir / "online")
    online = None if online_raw is None else (online_raw == 1)
    dev_type = _read_sysfs_str(dev_dir / "type") or "Mains"
    return {
        "name": dev_dir.name,
        "type": dev_type,
        "online": online,
    }


def _parse_battery_device(dev_dir: Path) -> dict[str, Any] | None:
    present_raw = _read_sysfs_int(dev_dir / "present")
    present = True if present_raw is None else (present_raw == 1)

    status_raw = _read_sysfs_str(dev_dir / "status")
    status_norm, status_label = _normalize_battery_status(status_raw)

    # Energy-based attributes (uWh / uW), standard on Toshiba & modern ACPI EC drivers
    energy_design_uwh = _read_sysfs_int(dev_dir / "energy_full_design")
    energy_full_uwh = _read_sysfs_int(dev_dir / "energy_full")
    energy_now_uwh = _read_sysfs_int(dev_dir / "energy_now")
    power_now_uw = _read_sysfs_int(dev_dir / "power_now")

    # Charge-based fallback attributes (uAh / uA + uV)
    charge_design_uah = _read_sysfs_int(dev_dir / "charge_full_design")
    charge_full_uah = _read_sysfs_int(dev_dir / "charge_full")
    charge_now_uah = _read_sysfs_int(dev_dir / "charge_now")
    current_now_ua = _read_sysfs_int(dev_dir / "current_now")
    voltage_now_uv = _read_sysfs_int(dev_dir / "voltage_now") or _read_sysfs_int(dev_dir / "voltage_min_design")

    if energy_design_uwh is None and charge_design_uah is not None and voltage_now_uv and voltage_now_uv > 0:
        energy_design_uwh = int((charge_design_uah * voltage_now_uv) / 1_000_000)
    if energy_full_uwh is None and charge_full_uah is not None and voltage_now_uv and voltage_now_uv > 0:
        energy_full_uwh = int((charge_full_uah * voltage_now_uv) / 1_000_000)
    if energy_now_uwh is None and charge_now_uah is not None and voltage_now_uv and voltage_now_uv > 0:
        energy_now_uwh = int((charge_now_uah * voltage_now_uv) / 1_000_000)
    if power_now_uw is None and current_now_ua is not None and voltage_now_uv and voltage_now_uv > 0:
        power_now_uw = int((abs(current_now_ua) * voltage_now_uv) / 1_000_000)

    # Capacity percentage (direct kernel sysfs preferred, ratio fallback if valid)
    cap = _read_sysfs_int(dev_dir / "capacity")
    if cap is not None:
        cap = max(0, min(100, cap))
    elif energy_now_uwh is not None and energy_full_uwh and energy_full_uwh > 0:
        cap = max(0, min(100, round((energy_now_uwh / energy_full_uwh) * 100)))
    elif charge_now_uah is not None and charge_full_uah and charge_full_uah > 0:
        cap = max(0, min(100, round((charge_now_uah / charge_full_uah) * 100)))

    design_wh = round(energy_design_uwh / 1_000_000.0, 2) if energy_design_uwh and energy_design_uwh > 0 else None
    full_wh = round(energy_full_uwh / 1_000_000.0, 2) if energy_full_uwh and energy_full_uwh > 0 else None
    now_wh = round(max(0, energy_now_uwh) / 1_000_000.0, 2) if energy_now_uwh is not None else None

    abs_power_uw = abs(power_now_uw) if power_now_uw is not None else None
    power_w = round(abs_power_uw / 1_000_000.0, 2) if abs_power_uw is not None else None
    voltage_v = round(voltage_now_uv / 1_000_000.0, 2) if voltage_now_uv and voltage_now_uv > 0 else None

    health_pct: float | None = None
    if energy_full_uwh and energy_design_uwh and energy_design_uwh > 0:
        health_pct = round(min(100.0, (energy_full_uwh / energy_design_uwh) * 100.0), 1)
    elif charge_full_uah and charge_design_uah and charge_design_uah > 0:
        health_pct = round(min(100.0, (charge_full_uah / charge_design_uah) * 100.0), 1)

    # Time estimates (prefer explicit sysfs time_to_*_now in seconds, otherwise honest rate derivation)
    runtime_min: int | None = None
    charge_min: int | None = None
    estimate_method = "unavailable"

    if status_norm == "discharging":
        tte_sec = _read_sysfs_int(dev_dir / "time_to_empty_now")
        if tte_sec is not None and 0 < tte_sec <= 72 * 3600:
            runtime_min = max(1, round(tte_sec / 60.0))
            estimate_method = "kernel_sysfs"
        elif energy_now_uwh is not None and energy_now_uwh > 0 and abs_power_uw is not None and 100_000 <= abs_power_uw <= 250_000_000:
            mins = round((energy_now_uwh / abs_power_uw) * 60.0)
            if 0 < mins <= 72 * 60:
                runtime_min = mins
                estimate_method = "rate_derived"
        elif charge_now_uah is not None and charge_now_uah > 0 and current_now_ua is not None and 10_000 <= abs(current_now_ua) <= 25_000_000:
            mins = round((charge_now_uah / abs(current_now_ua)) * 60.0)
            if 0 < mins <= 72 * 60:
                runtime_min = mins
                estimate_method = "rate_derived"

    elif status_norm == "charging":
        ttf_sec = _read_sysfs_int(dev_dir / "time_to_full_now")
        if ttf_sec is not None and 0 < ttf_sec <= 24 * 3600:
            charge_min = max(1, round(ttf_sec / 60.0))
            estimate_method = "kernel_sysfs"
        elif (
            energy_full_uwh is not None
            and energy_now_uwh is not None
            and energy_full_uwh > energy_now_uwh
            and abs_power_uw is not None
            and 100_000 <= abs_power_uw <= 250_000_000
        ):
            mins = round(((energy_full_uwh - energy_now_uwh) / abs_power_uw) * 60.0)
            if 0 < mins <= 24 * 60:
                charge_min = mins
                estimate_method = "rate_derived"
        elif (
            charge_full_uah is not None
            and charge_now_uah is not None
            and charge_full_uah > charge_now_uah
            and current_now_ua is not None
            and 10_000 <= abs(current_now_ua) <= 25_000_000
        ):
            mins = round(((charge_full_uah - charge_now_uah) / abs(current_now_ua)) * 60.0)
            if 0 < mins <= 24 * 60:
                charge_min = mins
                estimate_method = "rate_derived"

    cycle_raw = _read_sysfs_int(dev_dir / "cycle_count")
    cycle_count = cycle_raw if cycle_raw is not None and cycle_raw > 0 else None

    return {
        "name": dev_dir.name,
        "present": present,
        "status": status_norm,
        "status_label": status_label,
        "percentage": cap,
        "capacity_level": _read_sysfs_str(dev_dir / "capacity_level"),
        "technology": _read_sysfs_str(dev_dir / "technology"),
        "manufacturer": _read_sysfs_str(dev_dir / "manufacturer"),
        "model_name": _read_sysfs_str(dev_dir / "model_name"),
        "health_percent": health_pct,
        "health_status": _classify_health(health_pct),
        "design_capacity_wh": design_wh,
        "full_charge_capacity_wh": full_wh,
        "current_energy_wh": now_wh,
        "power_rate_w": power_w,
        "voltage_v": voltage_v,
        "cycle_count": cycle_count,
        "estimated_runtime_minutes": runtime_min,
        "estimated_charge_minutes": charge_min,
        "estimate_method": estimate_method,
        "_energy_now_uwh": energy_now_uwh,
        "_energy_full_uwh": energy_full_uwh,
        "_energy_design_uwh": energy_design_uwh,
    }


def _collect_uncached(sysfs_root: Path) -> dict[str, Any]:
    now_iso = datetime.now(timezone.utc).isoformat()
    if not is_power_monitor_enabled():
        return {
            "enabled": False,
            "supported": False,
            "power_mode": "disabled",
            "ac_connected": None,
            "battery_percent": None,
            "status": "disabled",
            "status_label": "Disabled",
            "estimated_runtime_minutes": None,
            "estimated_charge_minutes": None,
            "estimate_method": "unavailable",
            "health_percent": None,
            "health_status": "unknown",
            "design_capacity_wh": None,
            "full_charge_capacity_wh": None,
            "current_energy_wh": None,
            "power_rate_w": None,
            "cycle_count": None,
            "batteries": [],
            "adapters": [],
            "low_battery_warning": {
                "active": False,
                "level": "none",
                "threshold": None,
                "newly_triggered_threshold": None,
                "latched_thresholds": [],
                "message": "",
            },
            "updated_at": now_iso,
        }

    adapters: list[dict[str, Any]] = []
    batteries: list[dict[str, Any]] = []

    if sysfs_root.exists() and sysfs_root.is_dir():
        try:
            entries = sorted(sysfs_root.iterdir(), key=lambda p: p.name)
        except OSError:
            entries = []
        for dev_dir in entries:
            if not dev_dir.is_dir():
                continue
            scope = (_read_sysfs_str(dev_dir / "scope") or "").lower()
            if scope == "device":
                # Ignore peripheral batteries such as Bluetooth mice/keyboards
                continue
            dev_type = (_read_sysfs_str(dev_dir / "type") or "").strip().lower()
            if dev_type == "battery":
                parsed_bat = _parse_battery_device(dev_dir)
                if parsed_bat:
                    batteries.append(parsed_bat)
            elif dev_type in _ADAPTER_TYPES:
                adapters.append(_parse_adapter_device(dev_dir))

    active_batteries = [b for b in batteries if b["present"]]
    supported = bool(active_batteries or adapters)

    if not supported:
        return {
            "enabled": True,
            "supported": False,
            "power_mode": "unavailable",
            "ac_connected": None,
            "battery_percent": None,
            "status": "unavailable",
            "status_label": "Unavailable",
            "estimated_runtime_minutes": None,
            "estimated_charge_minutes": None,
            "estimate_method": "unavailable",
            "health_percent": None,
            "health_status": "unknown",
            "design_capacity_wh": None,
            "full_charge_capacity_wh": None,
            "current_energy_wh": None,
            "power_rate_w": None,
            "cycle_count": None,
            "batteries": [],
            "adapters": [],
            "low_battery_warning": {
                "active": False,
                "level": "none",
                "threshold": None,
                "newly_triggered_threshold": None,
                "latched_thresholds": [],
                "message": "",
            },
            "updated_at": now_iso,
        }

    known_online = [a["online"] for a in adapters if a["online"] is not None]
    ac_connected: bool | None = None
    if known_online:
        ac_connected = any(known_online)

    # Strip internal calculation fields when serializing per-battery list
    public_batteries = [
        {k: v for k, v in b.items() if not k.startswith("_")}
        for b in active_batteries
    ]

    primary = active_batteries[0] if active_batteries else None
    if len(active_batteries) > 1 and all(
        b["_energy_now_uwh"] is not None and b["_energy_full_uwh"] for b in active_batteries
    ):
        total_now = sum(int(b["_energy_now_uwh"]) for b in active_batteries)
        total_full = sum(int(b["_energy_full_uwh"]) for b in active_batteries)
        has_all_design = all(b["_energy_design_uwh"] for b in active_batteries)
        total_design = sum(int(b["_energy_design_uwh"]) for b in active_batteries) if has_all_design else 0
        pct = max(0, min(100, round((total_now / total_full) * 100))) if total_full > 0 else None
        health_pct = round(min(100.0, (total_full / total_design) * 100.0), 1) if total_design > 0 else None
        design_wh = round(total_design / 1_000_000.0, 2) if total_design > 0 else None
        full_wh = round(total_full / 1_000_000.0, 2) if total_full > 0 else None
        now_wh = round(total_now / 1_000_000.0, 2)
    elif primary:
        pct = primary["percentage"]
        health_pct = primary["health_percent"]
        design_wh = primary["design_capacity_wh"]
        full_wh = primary["full_charge_capacity_wh"]
        now_wh = primary["current_energy_wh"]
    else:
        pct = None
        health_pct = None
        design_wh = None
        full_wh = None
        now_wh = None

    if primary:
        status_norm = primary["status"]
        status_label = primary["status_label"]
        power_rate_w = primary["power_rate_w"]
        cycle_count = primary["cycle_count"]
        runtime_min = primary["estimated_runtime_minutes"]
        charge_min = primary["estimated_charge_minutes"]
        estimate_method = primary["estimate_method"]
    else:
        status_norm = "ac_only"
        status_label = "AC Mains Only (No Battery Present)"
        power_rate_w = None
        cycle_count = None
        runtime_min = None
        charge_min = None
        estimate_method = "unavailable"

    if ac_connected is True:
        power_mode = "ac"
    elif ac_connected is False:
        power_mode = "battery"
    elif status_norm == "discharging":
        power_mode = "battery"
    elif status_norm == "charging":
        power_mode = "ac"
    else:
        power_mode = "unknown"

    alerts = _evaluate_low_battery_alerts(
        power_mode=power_mode,
        status_norm=status_norm,
        percentage=pct,
        ac_connected=ac_connected,
    )

    return {
        "enabled": True,
        "supported": True,
        "power_mode": power_mode,
        "ac_connected": ac_connected,
        "battery_percent": pct,
        "status": status_norm,
        "status_label": status_label,
        "estimated_runtime_minutes": runtime_min,
        "estimated_charge_minutes": charge_min,
        "estimate_method": estimate_method,
        "health_percent": health_pct,
        "health_status": _classify_health(health_pct),
        "design_capacity_wh": design_wh,
        "full_charge_capacity_wh": full_wh,
        "current_energy_wh": now_wh,
        "power_rate_w": power_rate_w,
        "cycle_count": cycle_count,
        "batteries": public_batteries,
        "adapters": adapters,
        "low_battery_warning": alerts,
        "updated_at": now_iso,
    }


def collect_power_supply_telemetry(
    sysfs_root: Path | None = None,
    *,
    use_cache: bool = True,
) -> dict[str, Any]:
    """Read real laptop AC/battery metrics with short TTL caching to minimize host load."""
    root = sysfs_root or Path(
        str(getattr(settings, "POWER_SUPPLY_SYSFS_ROOT", "") or DEFAULT_SYSFS_POWER_SUPPLY)
    )
    if sysfs_root is not None or not use_cache:
        return _collect_uncached(root)

    now = time.monotonic()
    with _CACHE_LOCK:
        cached = _POWER_CACHE["payload"]
        if cached is not None and (now - _POWER_CACHE["ts"]) < _CACHE_TTL_SECONDS:
            return cached

    fresh = _collect_uncached(root)
    with _CACHE_LOCK:
        _POWER_CACHE["ts"] = time.monotonic()
        _POWER_CACHE["payload"] = fresh
    return fresh
