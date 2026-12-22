"""Real Linux host telemetry, redacted live log reader, and least-privilege service control."""

from __future__ import annotations

import json
import os
import platform
import re
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from django.conf import settings

_NET_LOCK = threading.Lock()
_LAST_NET_SAMPLE: dict[str, Any] = {"ts": 0.0, "rx": 0, "tx": 0}

_SECRET_REDACT_PATTERNS = [
    (re.compile(r"(?i)([A-Z0-9_]*(?:password|passwd|secret|token|api_key|kek|private_key|encryption_key)[A-Z0-9_]*)\s*[:=]\s*\S+"), r"\1=[REDACTED]"),
    (re.compile(r"(?i)(?:Cookie|Set-Cookie)\s*:\s*[^\r\n]+"), "Cookie: [REDACTED]"),
    (re.compile(r"postgres(?:ql)?://[^\s\"']+"), "postgresql://[REDACTED]"),
    (re.compile(r"(?i)bearer\s+[A-Za-z0-9._-]+"), "Bearer [REDACTED]"),
    (re.compile(r"-----BEGIN [A-Z ]+PRIVATE KEY-----.*?-----END [A-Z ]+PRIVATE KEY-----", re.S), "[REDACTED_PRIVATE_KEY]"),
]

_ALLOWED_SERVICES = ("unicert-web", "unicert-worker", "postgresql", "nginx", "avahi-daemon", "fail2ban")
_ALLOWED_CONTROL_ACTIONS = (
    "start_worker",
    "stop_worker",
    "restart_worker",
    "restart_web",
    "reload_nginx",
    "restart_db",
    "reboot",
    "poweroff",
)
_DEFAULT_OPS_SOCKET = "/run/unicert-ops/control.sock"


def _send_ops_helper_command(payload: dict[str, Any], timeout: float = 15.0) -> dict[str, Any] | None:
    """Communicate over the confined root helper UNIX socket without elevating privileges."""
    sock_path = str(getattr(settings, "UNICERT_OPS_SOCKET", os.environ.get("UNICERT_OPS_SOCKET", _DEFAULT_OPS_SOCKET))).strip()
    if not sock_path or not hasattr(socket, "AF_UNIX"):
        return None
    if not Path(sock_path).exists():
        return None
    client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        client.settimeout(timeout)
        client.connect(sock_path)
        client.sendall((json.dumps(payload) + "\n").encode("utf-8"))
        chunks: list[bytes] = []
        while True:
            data = client.recv(4096)
            if not data:
                break
            chunks.append(data)
            if b"\n" in data or sum(len(c) for c in chunks) > 16384:
                break
        raw = b"".join(chunks).split(b"\n", 1)[0].strip()
        return json.loads(raw.decode("utf-8")) if raw else None
    except Exception:
        return None
    finally:
        client.close()


def redact_log_text(text: str) -> str:
    cleaned = text
    for pat, repl in _SECRET_REDACT_PATTERNS:
        cleaned = pat.sub(repl, cleaned)
    return cleaned


def _run_cmd(cmd: list[str], timeout: float = 3.0) -> tuple[int, str]:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return proc.returncode, (proc.stdout or proc.stderr or "").strip()
    except Exception as exc:
        return 1, str(exc)


def _read_cpu_stats() -> dict[str, Any]:
    load_1, load_5, load_15 = (0.0, 0.0, 0.0)
    if hasattr(os, "getloadavg"):
        try:
            load_1, load_5, load_15 = os.getloadavg()
        except OSError:
            pass

    cpu_pct = 0.0
    stat_path = Path("/proc/stat")
    if stat_path.exists():
        def _sample():
            line = stat_path.read_text().splitlines()[0].split()[1:]
            vals = [int(x) for x in line[:8]]
            idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
            return sum(vals), idle

        t1, i1 = _sample()
        time.sleep(0.1)
        t2, i2 = _sample()
        dt = max(1, t2 - t1)
        cpu_pct = round(((dt - (i2 - i1)) / dt) * 100.0, 1)

    temp_c = None
    for tz in sorted(Path("/sys/class/thermal").glob("thermal_zone*/temp")) if Path("/sys/class/thermal").exists() else []:
        try:
            raw = int(tz.read_text().strip())
            temp_c = round(raw / 1000.0, 1) if raw > 200 else float(raw)
            break
        except Exception:
            continue

    return {
        "cores": os.cpu_count() or 1,
        "usage_percent": cpu_pct,
        "load_1m": round(load_1, 2),
        "load_5m": round(load_5, 2),
        "load_15m": round(load_15, 2),
        "temperature_c": temp_c,
    }


def _read_memory_stats() -> dict[str, Any]:
    meminfo = Path("/proc/meminfo")
    if meminfo.exists():
        kv: dict[str, int] = {}
        for line in meminfo.read_text().splitlines():
            parts = line.split(":")
            if len(parts) == 2:
                val = parts[1].strip().split()[0]
                if val.isdigit():
                    kv[parts[0]] = int(val)  # kB
        total_mb = round(kv.get("MemTotal", 0) / 1024, 1)
        avail_mb = round(kv.get("MemAvailable", 0) / 1024, 1)
        used_mb = round(max(0.0, total_mb - avail_mb), 1)
        swap_total_mb = round(kv.get("SwapTotal", 0) / 1024, 1)
        swap_free_mb = round(kv.get("SwapFree", 0) / 1024, 1)
        swap_used_mb = round(max(0.0, swap_total_mb - swap_free_mb), 1)
        return {
            "total_mb": total_mb,
            "used_mb": used_mb,
            "available_mb": avail_mb,
            "used_percent": round((used_mb / total_mb) * 100, 1) if total_mb else 0.0,
            "swap_total_mb": swap_total_mb,
            "swap_used_mb": swap_used_mb,
        }
    return {"total_mb": 0, "used_mb": 0, "available_mb": 0, "used_percent": 0, "swap_total_mb": 0, "swap_used_mb": 0}


def _read_network_stats() -> dict[str, Any]:
    net_dev = Path("/proc/net/dev")
    rx_total = 0
    tx_total = 0
    interfaces: list[str] = []
    if net_dev.exists():
        for line in net_dev.read_text().splitlines()[2:]:
            if ":" not in line:
                continue
            iface, data = line.split(":", 1)
            iface = iface.strip()
            if iface == "lo":
                continue
            cols = data.split()
            if len(cols) >= 9:
                interfaces.append(iface)
                rx_total += int(cols[0])
                tx_total += int(cols[8])

    now = time.monotonic()
    rx_bps = 0.0
    tx_bps = 0.0
    with _NET_LOCK:
        prev_ts = _LAST_NET_SAMPLE["ts"]
        if prev_ts > 0 and now > prev_ts:
            dt = now - prev_ts
            rx_bps = max(0.0, (rx_total - _LAST_NET_SAMPLE["rx"]) / dt)
            tx_bps = max(0.0, (tx_total - _LAST_NET_SAMPLE["tx"]) / dt)
        _LAST_NET_SAMPLE.update({"ts": now, "rx": rx_total, "tx": tx_total})

    return {
        "interfaces": interfaces,
        "rx_mb_total": round(rx_total / (1024 * 1024), 2),
        "tx_mb_total": round(tx_total / (1024 * 1024), 2),
        "rx_kbps": round(rx_bps / 1024.0, 2),
        "tx_kbps": round(tx_bps / 1024.0, 2),
    }


def collect_server_telemetry() -> dict[str, Any]:
    """Collect real-time Linux hardware, network, service, process, and disk health telemetry."""
    os_name = platform.platform()
    os_rel = Path("/etc/os-release")
    if os_rel.exists():
        for line in os_rel.read_text().splitlines():
            if line.startswith("PRETTY_NAME="):
                os_name = line.split("=", 1)[1].strip().strip('"')
                break

    uptime_sec = 0.0
    up_path = Path("/proc/uptime")
    if up_path.exists():
        uptime_sec = float(up_path.read_text().split()[0])

    rc_ip, ip_out = _run_cmd(["hostname", "-I"])
    ips = ip_out.split() if rc_ip == 0 and ip_out else []

    root_disk = shutil.disk_usage("/")
    data_root = Path(settings.PRIVATE_STORAGE_ROOT)
    data_disk = shutil.disk_usage(str(data_root if data_root.exists() else "/"))

    smart_status = "unavailable"
    for dev_candidate in ("/dev/sda", "/dev/nvme0n1", "/dev/vda"):
        if Path(dev_candidate).exists():
            helper_res = _send_ops_helper_command({"op": "smartctl", "device": dev_candidate}, timeout=3.0)
            if isinstance(helper_res, dict) and helper_res.get("smart_status") in ("PASSED", "FAILED", "OK"):
                smart_status = str(helper_res["smart_status"])
            break

    services: dict[str, str] = {}
    if shutil.which("systemctl"):
        for svc in _ALLOWED_SERVICES:
            _, state = _run_cmd(["systemctl", "is-active", svc], timeout=2.0)
            services[svc] = state or "unknown"

    processes: list[dict[str, Any]] = []
    if shutil.which("ps"):
        rc_ps, ps_out = _run_cmd(["ps", "-eo", "pid,comm,%cpu,%mem,rss", "--sort=-rss"], timeout=2.0)
        if rc_ps == 0:
            for line in ps_out.splitlines()[1:9]:
                cols = line.split(None, 4)
                if len(cols) == 5:
                    processes.append(
                        {
                            "pid": int(cols[0]),
                            "command": cols[1],
                            "cpu_percent": float(cols[2]),
                            "mem_percent": float(cols[3]),
                            "rss_mb": round(int(cols[4]) / 1024.0, 1),
                        }
                    )

    reboots: list[str] = []
    if shutil.which("last"):
        rc_rb, rb_out = _run_cmd(["last", "-n", "5", "-x", "reboot"], timeout=2.0)
        if rc_rb == 0 and rb_out:
            reboots = [l for l in rb_out.splitlines() if l.startswith("reboot")][:5]

    from apps.audit.home_server_power import collect_power_supply_telemetry

    try:
        power_supply = collect_power_supply_telemetry()
    except Exception:
        # Optional laptop battery telemetry must never break general host telemetry
        power_supply = {"enabled": False, "supported": False}

    return {
        "host": {
            "hostname": socket.gethostname(),
            "ip_addresses": ips,
            "os": os_name,
            "uptime_seconds": round(uptime_sec),
        },
        "cpu": _read_cpu_stats(),
        "memory": _read_memory_stats(),
        "disk": {
            "root_total_gb": round(root_disk.total / (1024**3), 2),
            "root_used_gb": round(root_disk.used / (1024**3), 2),
            "root_free_gb": round(root_disk.free / (1024**3), 2),
            "root_used_percent": round((root_disk.used / root_disk.total) * 100, 1) if root_disk.total else 0.0,
            "data_free_gb": round(data_disk.free / (1024**3), 2),
            "smart_health": smart_status,
        },
        "network": _read_network_stats(),
        "power_supply": power_supply,
        "services": services,
        "processes": processes,
        "recent_reboots": reboots,
    }


def _classify_level(line: str) -> str:
    up = line.upper()
    if any(k in up for k in ("ERROR", "CRITICAL", "FATAL", "FAILED", "EXCEPTION", "TRACEBACK")):
        return "ERROR"
    if any(k in up for k in ("WARN", "WARNING", "DENIED", "TIMEOUT", "INVALID")):
        return "WARN"
    return "INFO"


def read_server_logs(source: str = "app", query: str = "", level: str = "ALL", lines: int = 100) -> list[dict[str, str]]:
    """Read and redact real logs from journald, application logs, Nginx, or PostgreSQL."""
    limit = max(10, min(int(lines), 300))
    raw_lines: list[str] = []

    if source == "app":
        log_dir = os.environ.get("LOG_DIR", "/var/log/unicert")
        app_log = Path(log_dir) / "unicert.log"
        if app_log.exists():
            raw_lines.extend(app_log.read_text(errors="replace").splitlines()[-limit:])
        if shutil.which("journalctl"):
            _, out = _run_cmd(["journalctl", "-u", "unicert-web", "-u", "unicert-worker", "-n", str(limit), "--no-pager", "--output=short-iso"])
            if out:
                raw_lines.extend(out.splitlines())
    elif source == "sys" and shutil.which("journalctl"):
        _, out = _run_cmd(["journalctl", "-n", str(limit), "--no-pager", "--output=short-iso"])
        raw_lines = out.splitlines() if out else []
    elif source == "ssh" and shutil.which("journalctl"):
        _, out = _run_cmd(["journalctl", "-u", "ssh", "-n", str(limit), "--no-pager", "--output=short-iso"])
        raw_lines = out.splitlines() if out else []
    elif source == "db" and shutil.which("journalctl"):
        _, out = _run_cmd(["journalctl", "-u", "postgresql", "-n", str(limit), "--no-pager", "--output=short-iso"])
        raw_lines = out.splitlines() if out else []
    elif source == "nginx":
        for p in (Path("/var/log/nginx/unicert-error.log"), Path("/var/log/nginx/unicert-access.log")):
            if p.exists():
                raw_lines.extend(p.read_text(errors="replace").splitlines()[-(limit // 2):])

    q_lower = query.strip().lower()
    lvl_upper = level.strip().upper()
    entries: list[dict[str, str]] = []
    for line in raw_lines[-limit:]:
        safe_line = redact_log_text(line)
        if q_lower and q_lower not in safe_line.lower():
            continue
        lvl = _classify_level(safe_line)
        if lvl_upper != "ALL" and lvl != lvl_upper:
            continue
        entries.append({"level": lvl, "message": safe_line})
    return entries[-limit:]


def collect_app_services_status() -> dict[str, Any]:
    """Sanitized service state for authorized online Admins (never exposes internal IPs or SSH logs)."""
    services: dict[str, str] = {}
    for svc in ("unicert-web", "unicert-worker", "postgresql", "nginx"):
        if shutil.which("systemctl"):
            rc, out = _run_cmd(["systemctl", "is-active", svc], timeout=2.0)
            services[svc] = out if rc == 0 else (out or "inactive")
        else:
            services[svc] = "managed-externally"
    return {"services": services}


def execute_server_control(action: str, allow_host_power: bool = False) -> tuple[bool, str]:
    """Execute a strictly allowlisted systemd control operation via isolated UNIX helper socket."""
    act = str(action or "").strip().lower()
    if act not in _ALLOWED_CONTROL_ACTIONS:
        return False, "Unsupported control action."
    if act in ("reboot", "poweroff"):
        env_allowed = bool(getattr(settings, "ALLOW_WEB_POWER_OPS", False))
        if not (allow_host_power and env_allowed):
            return False, "Host power operations are disabled via the web interface."
    res = _send_ops_helper_command(
        {
            "op": "control",
            "action": act,
            "allow_host_power": bool(allow_host_power and getattr(settings, "ALLOW_WEB_POWER_OPS", False)),
        },
        timeout=15.0,
    )
    if res is None:
        return False, "Privileged host-ops helper service is not active on this server."
    if res.get("ok"):
        return True, str(res.get("detail") or f"Action '{act}' completed.")
    return False, str(res.get("detail") or f"Action '{act}' could not be completed on the server.")
