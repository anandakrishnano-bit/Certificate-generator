"""Tests for optional, isolated Toshiba home-server power & battery telemetry."""

from __future__ import annotations

from pathlib import Path

import pytest
from django.test import override_settings
from rest_framework.test import APIClient

from apps.accounts.models import User, UserRole
from apps.audit.home_server_power import collect_power_supply_telemetry, reset_power_monitor_state
from apps.audit.server_ops import collect_server_telemetry
from tests.helpers import create_mfa_admin


def _write_sysfs_node(root: Path, name: str, attrs: dict[str, str]) -> Path:
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    for k, v in attrs.items():
        (d / k).write_text(v, encoding="utf-8")
    return d


def test_disabled_by_default_in_production_and_graceful_when_missing(tmp_path: Path) -> None:
    reset_power_monitor_state()
    sys_dir = tmp_path / "power_supply"
    _write_sysfs_node(sys_dir, "AC0", {"type": "Mains", "online": "1"})
    _write_sysfs_node(sys_dir, "BAT0", {"type": "Battery", "present": "1", "status": "Charging", "capacity": "50"})

    with override_settings(ENVIRONMENT_LABEL="PRODUCTION", ENABLE_LAPTOP_POWER_MONITOR="auto"):
        res = collect_power_supply_telemetry(sys_dir)
        assert res["enabled"] is False
        assert res["supported"] is False
        assert res["power_mode"] == "disabled"

    # Explicit false keeps disabled even in staging
    with override_settings(ENVIRONMENT_LABEL="STAGING-TESTING", ENABLE_LAPTOP_POWER_MONITOR="false"):
        res2 = collect_power_supply_telemetry(sys_dir)
        assert res2["enabled"] is False

    # Missing sysfs hardware directory on non-laptop server must never fail
    with override_settings(ENVIRONMENT_LABEL="STAGING-TESTING", ENABLE_LAPTOP_POWER_MONITOR="auto"):
        res3 = collect_power_supply_telemetry(tmp_path / "does_not_exist")
        assert res3["enabled"] is True
        assert res3["supported"] is False
        assert res3["power_mode"] == "unavailable"


def test_dynamic_discovery_ignores_peripheral_and_calculates_toshiba_metrics(tmp_path: Path) -> None:
    reset_power_monitor_state()
    sys_dir = tmp_path / "power_supply"
    # Dynamic device names (not hardcoded BAT0/AC0)
    _write_sysfs_node(sys_dir, "ADP1", {"type": "Mains", "online": "1"})
    _write_sysfs_node(
        sys_dir,
        "hidpp_battery_0",
        {"type": "Battery", "scope": "Device", "present": "1", "status": "Discharging", "capacity": "90"},
    )
    _write_sysfs_node(
        sys_dir,
        "BATC",
        {
            "type": "Battery",
            "present": "1",
            "status": "Charging",
            "capacity": "23",
            "technology": "Li-ion",
            "manufacturer": "TKBSS",
            "model_name": "NS2P3SZMC4WR",
            "energy_full_design": "48400000",
            "energy_full": "23463000",
            "energy_now": "5511000",
            "power_now": "32142000",
            "voltage_now": "11919000",
            "cycle_count": "0",
        },
    )

    with override_settings(ENVIRONMENT_LABEL="STAGING-TESTING", ENABLE_LAPTOP_POWER_MONITOR="true"):
        res = collect_power_supply_telemetry(sys_dir)

    assert res["enabled"] is True
    assert res["supported"] is True
    assert res["power_mode"] == "ac"
    assert res["ac_connected"] is True
    assert res["battery_percent"] == 23
    assert res["status"] == "charging"
    assert res["health_percent"] == 48.5
    assert res["health_status"] == "degraded"
    assert res["design_capacity_wh"] == 48.4
    assert res["full_charge_capacity_wh"] == 23.46
    assert res["current_energy_wh"] == 5.51
    assert res["power_rate_w"] == 32.14
    assert res["estimated_charge_minutes"] == 34
    assert res["estimated_runtime_minutes"] is None
    assert res["estimate_method"] == "rate_derived"
    # Linux ACPI EC cycle_count=0 reports unsupported rather than false 0 cycles
    assert res["cycle_count"] is None
    assert len(res["batteries"]) == 1
    assert res["batteries"][0]["name"] == "BATC"
    # Charging on AC must NOT fire discharging low-battery alert
    assert res["low_battery_warning"]["active"] is False


def test_discharging_runtime_and_non_repeating_low_battery_thresholds(tmp_path: Path) -> None:
    reset_power_monitor_state()
    sys_dir = tmp_path / "power_supply"
    _write_sysfs_node(sys_dir, "AC0", {"type": "Mains", "online": "0"})
    bat_dir = _write_sysfs_node(
        sys_dir,
        "BAT0",
        {
            "type": "Battery",
            "present": "1",
            "status": "Discharging",
            "capacity": "24",
            "energy_full_design": "48400000",
            "energy_full": "24000000",
            "energy_now": "5760000",
            "power_now": "11520000",
        },
    )

    with override_settings(ENVIRONMENT_LABEL="STAGING-TESTING"):
        # First poll <= 25% triggers threshold 25 once
        r1 = collect_power_supply_telemetry(sys_dir)
        assert r1["power_mode"] == "battery"
        assert r1["ac_connected"] is False
        assert r1["estimated_runtime_minutes"] == 30
        assert r1["estimated_charge_minutes"] is None
        assert r1["low_battery_warning"]["active"] is True
        assert r1["low_battery_warning"]["level"] == "low_25"
        assert r1["low_battery_warning"]["newly_triggered_threshold"] == 25

        # Second poll at 22% stays active banner but does NOT re-trigger event
        (bat_dir / "capacity").write_text("22", encoding="utf-8")
        r2 = collect_power_supply_telemetry(sys_dir)
        assert r2["low_battery_warning"]["active"] is True
        assert r2["low_battery_warning"]["threshold"] == 25
        assert r2["low_battery_warning"]["newly_triggered_threshold"] is None

        # Drop <= 10% triggers threshold 10 once
        (bat_dir / "capacity").write_text("10", encoding="utf-8")
        r3 = collect_power_supply_telemetry(sys_dir)
        assert r3["low_battery_warning"]["level"] == "critical_10"
        assert r3["low_battery_warning"]["newly_triggered_threshold"] == 10

        # Subsequent poll at 9% does NOT repeat threshold 10 notification
        (bat_dir / "capacity").write_text("9", encoding="utf-8")
        r4 = collect_power_supply_telemetry(sys_dir)
        assert r4["low_battery_warning"]["threshold"] == 10
        assert r4["low_battery_warning"]["newly_triggered_threshold"] is None

        # Reconnecting AC clears latched thresholds cleanly
        (sys_dir / "AC0" / "online").write_text("1", encoding="utf-8")
        (bat_dir / "status").write_text("Charging", encoding="utf-8")
        r5 = collect_power_supply_telemetry(sys_dir)
        assert r5["low_battery_warning"]["active"] is False
        assert r5["low_battery_warning"]["latched_thresholds"] == []


def test_charge_units_kernel_eta_and_unsupported_partial_readings(tmp_path: Path) -> None:
    reset_power_monitor_state()
    sys_dir = tmp_path / "power_supply"
    _write_sysfs_node(sys_dir, "USB0", {"type": "USB_PD", "online": "0"})
    _write_sysfs_node(
        sys_dir,
        "BAT1",
        {
            "type": "Battery",
            "present": "1",
            "status": "Discharging",
            "charge_full_design": "4000000",
            "charge_full": "3600000",
            "charge_now": "1800000",
            "voltage_now": "11100000",
            "current_now": "900000",
            "time_to_empty_now": "3600",
        },
    )

    with override_settings(ENABLE_LAPTOP_POWER_MONITOR="true"):
        res = collect_power_supply_telemetry(sys_dir)
    assert res["battery_percent"] == 50  # Derived cleanly from charge_now / charge_full
    assert res["health_percent"] == 90.0
    assert res["health_status"] == "good"
    assert res["estimated_runtime_minutes"] == 60
    assert res["estimate_method"] == "kernel_sysfs"

    # Battery reporting 0 power_now and missing design capacity returns honest None/unavailable fields
    sys_missing = tmp_path / "missing_attrs"
    _write_sysfs_node(sys_missing, "ADP0", {"type": "Mains", "online": "0"})
    _write_sysfs_node(
        sys_missing,
        "BAT0",
        {"type": "Battery", "present": "1", "status": "Discharging", "capacity": "65", "power_now": "0"},
    )
    with override_settings(ENABLE_LAPTOP_POWER_MONITOR="true"):
        res_partial = collect_power_supply_telemetry(sys_missing)
    assert res_partial["battery_percent"] == 65
    assert res_partial["estimated_runtime_minutes"] is None
    assert res_partial["estimate_method"] == "unavailable"
    assert res_partial["health_percent"] is None
    assert res_partial["design_capacity_wh"] is None


@pytest.mark.django_db
def test_server_ops_telemetry_rbac_lan_guard_and_non_fatal_power_failure(tmp_path: Path, monkeypatch) -> None:
    reset_power_monitor_state()
    admin, _ = create_mfa_admin(username="pwr_adm", password="StrongAdm!2026")
    fac = User.objects.create_user(username="pwr_fac", password="StrongFac!2026", role=UserRole.FACULTY)
    stu = User.objects.create_user(username="pwr_stu", password="StrongStu!2026", role=UserRole.STUDENT)

    sys_dir = tmp_path / "power_supply"
    _write_sysfs_node(sys_dir, "AC0", {"type": "Mains", "online": "1"})
    _write_sysfs_node(sys_dir, "BAT0", {"type": "Battery", "present": "1", "status": "Full", "capacity": "100"})

    with override_settings(
        ENVIRONMENT_LABEL="STAGING-TESTING",
        ENABLE_LAPTOP_POWER_MONITOR="true",
        POWER_SUPPLY_SYSFS_ROOT=str(sys_dir),
    ):
        c_stu = APIClient()
        c_stu.force_authenticate(user=stu)
        assert c_stu.get("/api/admin/server-ops/telemetry/", REMOTE_ADDR="192.168.1.25").status_code == 403

        c_fac = APIClient()
        c_fac.force_authenticate(user=fac)
        assert c_fac.get("/api/admin/server-ops/telemetry/", REMOTE_ADDR="192.168.1.25").status_code == 403

        c_adm = APIClient()
        c_adm.force_authenticate(user=admin)
        # Blocked over public tunnel
        assert (
            c_adm.get(
                "/api/admin/server-ops/telemetry/",
                REMOTE_ADDR="127.0.0.1",
                HTTP_CF_CONNECTING_IP="198.51.100.77",
            ).status_code
            == 403
        )
        # Allowed on Private LAN
        resp = c_adm.get("/api/admin/server-ops/telemetry/", REMOTE_ADDR="192.168.220.50")
        assert resp.status_code == 200
        body = resp.json()
        assert body["power_supply"]["supported"] is True
        assert body["power_supply"]["power_mode"] == "ac"
        assert body["power_supply"]["battery_percent"] == 100

    # Fault in optional power collector must never crash core telemetry endpoint
    def _boom():
        raise RuntimeError("sysfs hardware fault")

    monkeypatch.setattr("apps.audit.home_server_power.collect_power_supply_telemetry", _boom)
    tel = collect_server_telemetry()
    assert tel["power_supply"]["enabled"] is False
    assert "cpu" in tel and "memory" in tel
