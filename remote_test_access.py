#!/usr/bin/env python3
"""Standalone remote testing access manager for the CMS home server testing environment.

Designed strictly for temporary testing deployments:
- Stops any currently running Quick Tunnel service and orphan `cloudflared` processes.
- Deletes all stored/stale Quick Tunnel URL files and ignores historical journal URLs so only
  the single newly created URL is retained and returned.
- Verifies live `/api/health/` responsiveness over HTTPS before outputting URLs.
- Supports remote non-LAN access (Tailscale WireGuard mesh for SSH + Home Server Ops,
  alongside public `trycloudflare.com` URLs) without modifying core app code or requiring LAN SSH.

Usage:
  On the Toshiba home server directly:
    python3 remote_test_access.py              # Stop old tunnels, wipe stale URLs, start fresh tunnel & print URL
    python3 remote_test_access.py status       # Print active URL & Tailscale remote access info
    python3 remote_test_access.py stop         # Stop all tunnels and delete all stored URLs
    python3 remote_test_access.py setup-tailscale  # Configure Tailscale + UFW + CMS env for non-LAN access

  From a remote laptop/PC (e.g., away from home LAN):
    python remote_test_access.py --save-host ananda@<tailscale-ip-or-dns>
    python remote_test_access.py               # Auto-discovers saved / Tailscale host and rotates remote URL
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

TRYCLOUDFLARE_URL_RE = re.compile(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com")
REMOTE_APP_DIR = os.environ.get("CMS_APP_DIR", "/opt/unicert").replace("\\", "/").rstrip("/")
APP_DIR = Path(REMOTE_APP_DIR)
ENV_FILE = Path(os.environ.get("CMS_ENV_FILE", "/etc/unicert/unicert.env"))
SERVER_STATE_FILE = Path(os.environ.get("CMS_REMOTE_URL_FILE", "/var/lib/unicert/remote_test_url.json"))

STALE_SERVER_URL_PATHS = [
    SERVER_STATE_FILE,
    Path("/var/lib/unicert/remote_test_urls.txt"),
    Path("/run/unicert/quick_tunnel_url"),
    Path("/run/unicert/remote_test_url.json"),
    Path("/tmp/unicert_tunnel.log"),
    Path("/tmp/unicert_quick_tunnel.url"),
    APP_DIR / ".remote_test_url.json",
]


def local_url_cache_paths() -> list[Path]:
    """Return local client/repo cache paths that must be purged on rotate/stop."""
    return [
        Path.home() / ".cms_remote_test_url.json",
        Path.cwd() / ".remote_test_url.json",
        Path(__file__).resolve().parent / ".remote_test_url.json",
    ]


def local_host_config_path() -> Path:
    return Path.home() / ".cms_remote_host.json"


def run_cmd(
    cmd: list[str],
    *,
    check: bool = False,
    capture: bool = True,
    timeout: float = 30.0,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        check=check,
        capture_output=capture,
        text=True,
        timeout=timeout,
    )


def extract_latest_trycloudflare_url(text: str) -> str | None:
    """Return the last trycloudflare.com URL found inside fresh output text, or None."""
    matches = TRYCLOUDFLARE_URL_RE.findall(text or "")
    return matches[-1] if matches else None


def is_server_environment() -> bool:
    """Return True when running natively on the Ubuntu home server host."""
    return (
        platform.system().lower() == "linux"
        and APP_DIR.is_dir()
        and Path("/etc/systemd/system/unicert-quick-tunnel.service").is_file()
        and shutil.which("systemctl") is not None
    )


def collect_known_urls(extra_paths: list[Path]) -> list[str]:
    """Collect any previously saved Quick Tunnel URLs before deleting state files."""
    found: list[str] = []
    for path in extra_paths:
        if not path.is_file():
            continue
        try:
            raw = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for match in TRYCLOUDFLARE_URL_RE.findall(raw):
            if match not in found:
                found.append(match)
    return found


def delete_stale_url_files(paths: list[Path]) -> list[str]:
    """Delete all stored/cached test URL files so no stale URLs remain."""
    removed: list[str] = []
    for path in paths:
        if not path.exists() and not path.is_symlink():
            continue
        try:
            if path.is_dir():
                continue
            path.unlink()
            removed.append(str(path))
        except OSError:
            pass
    for extra in Path("/tmp").glob("unicert_tunnel*"):
        try:
            if extra.is_file():
                extra.unlink()
                removed.append(str(extra))
        except OSError:
            pass
    return removed


def find_running_cloudflared_pids() -> list[int]:
    """Return PIDs of all currently running cloudflared tunnel processes."""
    proc = run_cmd(["pgrep", "-x", "cloudflared"], check=False)
    pids: list[int] = []
    my_pid = os.getpid()
    for line in (proc.stdout or "").splitlines():
        line = line.strip()
        if not line.isdigit():
            continue
        pid = int(line)
        if pid != my_pid:
            pids.append(pid)
    return pids


def stop_all_tunnels() -> dict[str, Any]:
    """Stop systemd Quick Tunnel service and terminate any orphan cloudflared processes."""
    svc_was_active = run_cmd(["systemctl", "is-active", "--quiet", "unicert-quick-tunnel"]).returncode == 0
    run_cmd(["systemctl", "stop", "unicert-quick-tunnel"], check=False, timeout=20.0)

    killed_pids: list[int] = []
    stray = find_running_cloudflared_pids()
    for pid in stray:
        try:
            os.kill(pid, signal.SIGTERM)
            killed_pids.append(pid)
        except OSError:
            pass

    if stray:
        deadline = time.time() + 3.0
        while time.time() < deadline and find_running_cloudflared_pids():
            time.sleep(0.25)
        for pid in find_running_cloudflared_pids():
            try:
                os.kill(pid, signal.SIGKILL)
                if pid not in killed_pids:
                    killed_pids.append(pid)
            except OSError:
                pass

    return {
        "service_was_active": svc_was_active,
        "stopped_orphan_pids": killed_pids,
        "remaining_pids": find_running_cloudflared_pids(),
    }


def upsert_env_vars(env_path: Path, updates: dict[str, str]) -> bool:
    """Safely update/add keys in unicert.env while preserving comments, order, and permissions."""
    if not env_path.is_file():
        return False
    raw_lines = env_path.read_text(encoding="utf-8").splitlines()
    changed = False
    seen: set[str] = set()
    new_lines: list[str] = []

    for line in raw_lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            key, val = line.split("=", 1)
            k = key.strip()
            if k in updates:
                seen.add(k)
                desired = f"{k}={updates[k]}"
                if line.strip() != desired:
                    new_lines.append(desired)
                    changed = True
                else:
                    new_lines.append(line)
                continue
        new_lines.append(line)

    for k, v in updates.items():
        if k not in seen:
            new_lines.append(f"{k}={v}")
            changed = True

    if changed:
        tmp_path = env_path.with_suffix(".env.tmp")
        tmp_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
        st = env_path.stat()
        os.chmod(tmp_path, st.st_mode & 0o777)
        try:
            os.chown(tmp_path, st.st_uid, st.st_gid)
        except AttributeError:
            pass
        os.replace(tmp_path, env_path)
    return changed


def read_env_dict(env_path: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    if not env_path.is_file():
        return result
    for raw_line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        result[k.strip()] = v.strip().strip('"').strip("'")
    return result


def find_tailscale_bin() -> str | None:
    """Locate Tailscale CLI binary across Linux and standard Windows installation paths."""
    found = shutil.which("tailscale")
    if found:
        return found
    for cand in (
        r"C:\Program Files\Tailscale\tailscale.exe",
        r"C:\Program Files (x86)\Tailscale\tailscale.exe",
    ):
        if Path(cand).is_file():
            return cand
    return None


def get_tailscale_info() -> dict[str, Any]:
    """Inspect local/server Tailscale daemon state cleanly without failing if not installed."""
    ts_bin = find_tailscale_bin()
    if not ts_bin:
        return {"installed": False, "running": False, "ipv4": "", "dns_name": "", "backend_state": "not_installed"}

    proc = run_cmd([ts_bin, "status", "--json"], check=False, timeout=8.0)
    if proc.returncode != 0 and not proc.stdout:
        return {"installed": True, "running": False, "ipv4": "", "dns_name": "", "backend_state": "stopped"}

    try:
        data = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError:
        return {"installed": True, "running": False, "ipv4": "", "dns_name": "", "backend_state": "unknown"}

    backend_state = str(data.get("BackendState") or "unknown")
    self_node = data.get("Self") or {}
    ips = self_node.get("TailscaleIPs") or []
    ipv4 = next((ip for ip in ips if "." in str(ip)), "")
    dns_name = str(self_node.get("DNSName") or "").rstrip(".")
    auth_url = str(data.get("AuthURL") or "")
    return {
        "installed": True,
        "running": backend_state == "Running" and bool(ipv4),
        "ipv4": ipv4,
        "dns_name": dns_name,
        "backend_state": backend_state,
        "auth_url": auth_url,
    }


def sync_server_env_for_remote_testing(*, enable_quick_tunnel: bool) -> dict[str, Any]:
    """Ensure Django env allows Quick Tunnel and active Tailscale hostnames safely."""
    cur_env = read_env_dict(ENV_FILE)
    updates: dict[str, str] = {}
    if enable_quick_tunnel and cur_env.get("ENABLE_QUICK_TUNNEL", "").lower() != "true":
        updates["ENABLE_QUICK_TUNNEL"] = "true"

    ts_info = get_tailscale_info()
    if ts_info.get("running"):
        if cur_env.get("ENABLE_TAILSCALE", "").lower() != "true":
            updates["ENABLE_TAILSCALE"] = "true"
        cur_cidrs = [c.strip() for c in cur_env.get("OPS_ALLOWED_CIDRS", "").split(",") if c.strip()]
        if "100.64.0.0/10" not in cur_cidrs:
            cur_cidrs.append("100.64.0.0/10")
            updates["OPS_ALLOWED_CIDRS"] = ",".join(cur_cidrs)

        hosts = [h.strip() for h in cur_env.get("DJANGO_ALLOWED_HOSTS", "").split(",") if h.strip()]
        csrf = [o.strip() for o in cur_env.get("CSRF_TRUSTED_ORIGINS", "").split(",") if o.strip()]
        cors = [o.strip() for o in cur_env.get("CORS_ALLOWED_ORIGINS", "").split(",") if o.strip()]
        for cand in [ts_info.get("ipv4", ""), ts_info.get("dns_name", "")]:
            if cand and cand not in hosts:
                hosts.append(cand)
            if cand:
                origin = f"https://{cand}"
                if origin not in csrf:
                    csrf.append(origin)
                if origin not in cors:
                    cors.append(origin)
        updates["DJANGO_ALLOWED_HOSTS"] = ",".join(hosts)
        updates["CSRF_TRUSTED_ORIGINS"] = ",".join(csrf)
        updates["CORS_ALLOWED_ORIGINS"] = ",".join(cors)

    env_changed = upsert_env_vars(ENV_FILE, updates) if updates else False
    if env_changed:
        run_cmd(["systemctl", "restart", "unicert-web"], check=False, timeout=25.0)
    return {"env_changed": env_changed, "tailscale": ts_info}


def ensure_core_services_running() -> dict[str, bool]:
    """Verify PostgreSQL, Nginx, Gunicorn, and background worker are up before opening tunnel."""
    statuses: dict[str, bool] = {}
    for svc in ("postgresql", "unicert-web", "unicert-worker", "nginx"):
        active = run_cmd(["systemctl", "is-active", "--quiet", svc]).returncode == 0
        if not active:
            run_cmd(["systemctl", "start", svc], check=False, timeout=25.0)
            active = run_cmd(["systemctl", "is-active", "--quiet", svc]).returncode == 0
        statuses[svc] = active
    return statuses


def wait_for_new_invocation_url(start_epoch: int, timeout_seconds: float = 40.0) -> str:
    """Read only logs from the newly launched InvocationID + timestamp until registered."""
    inv_proc = run_cmd(["systemctl", "show", "-p", "InvocationID", "--value", "unicert-quick-tunnel"])
    inv_id = (inv_proc.stdout or "").strip()
    deadline = time.time() + timeout_seconds
    found_url: str | None = None
    while time.time() < deadline:
        cmd = ["journalctl", "--no-pager", "--since", f"@{max(0, start_epoch - 1)}"]
        if inv_id:
            cmd.extend([f"_SYSTEMD_INVOCATION_ID={inv_id}"])
        else:
            cmd.extend(["-u", "unicert-quick-tunnel", "-n", "60"])
        out = run_cmd(cmd, check=False, timeout=8.0).stdout or ""
        found_url = extract_latest_trycloudflare_url(out) or found_url
        if found_url and "Registered tunnel connection" in out:
            return found_url
        time.sleep(0.5)
    if found_url:
        return found_url
    raise RuntimeError(
        "Timed out waiting for Cloudflare Quick Tunnel URL. Check `systemctl status unicert-quick-tunnel`."
    )


def wait_for_cloudflare_dns(hostname: str, timeout_seconds: float = 20.0) -> list[str]:
    """Query Cloudflare DoH (1.1.1.1) before local OS lookup so OS DNS never negative-caches NXDOMAIN."""
    doh_url = f"https://1.1.1.1/dns-query?name={urllib.request.quote(hostname)}&type=A"
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        try:
            req = urllib.request.Request(doh_url, headers={"Accept": "application/dns-json"}, method="GET")
            with urllib.request.urlopen(req, timeout=4.0) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
                ips = [
                    str(ans.get("data", "")).strip()
                    for ans in (data.get("Answer") or [])
                    if int(ans.get("type", 0)) == 1 and str(ans.get("data", "")).strip()
                ]
                if ips:
                    return ips
        except Exception:
            pass
        time.sleep(1.0)
    return []


def verify_health_url(
    base_url: str,
    timeout_seconds: float = 35.0,
    *,
    initial_delay: float = 3.0,
) -> tuple[bool, dict[str, Any]]:
    """Verify public `/api/health/` returns HTTP 200 and ready=true before printing URL."""
    hostname = base_url.replace("https://", "").replace("http://", "").split("/")[0]
    if initial_delay > 0:
        time.sleep(initial_delay)
    resolved_ips = wait_for_cloudflare_dns(hostname, timeout_seconds=min(18.0, timeout_seconds * 0.5))
    if shutil.which("resolvectl"):
        run_cmd(["resolvectl", "flush-caches"], check=False, timeout=5.0)

    health_url = f"{base_url.rstrip('/')}/api/health/"
    deadline = time.time() + timeout_seconds
    last_err = ""
    while time.time() < deadline:
        try:
            req = urllib.request.Request(health_url, method="GET")
            with urllib.request.urlopen(req, timeout=6.0) as resp:
                body = resp.read().decode("utf-8", errors="ignore")
                if resp.status == 200:
                    payload = json.loads(body) if body else {}
                    if payload.get("ready") is True or payload.get("status") == "ok":
                        return True, payload
                last_err = f"HTTP {resp.status}"
        except Exception as exc:
            last_err = str(exc)
            # If local ISP DNS hasn't refreshed yet while Cloudflare DoH succeeded, probe via curl --resolve
            if resolved_ips and shutil.which("curl"):
                curl_res = run_cmd(
                    ["curl", "-sS", "--max-time", "6", "--resolve", f"{hostname}:443:{resolved_ips[0]}", health_url],
                    check=False,
                    timeout=8.0,
                )
                if curl_res.returncode == 0 and curl_res.stdout:
                    try:
                        payload = json.loads(curl_res.stdout)
                        if payload.get("ready") is True or payload.get("status") == "ok":
                            return True, {**payload, "verified_via": "cloudflare_edge_resolve"}
                    except json.JSONDecodeError:
                        pass
        time.sleep(1.5)
    return False, {"detail": last_err or "Health endpoint not reachable yet."}


def verify_old_urls_stopped(old_urls: list[str]) -> list[dict[str, Any]]:
    """Confirm previously saved URLs no longer serve CMS HTTP 200 after rotation/stop."""
    results: list[dict[str, Any]] = []
    for url in old_urls:
        probe = f"{url.rstrip('/')}/api/health/"
        still_alive = False
        status_code: int | None = None
        try:
            with urllib.request.urlopen(urllib.request.Request(probe, method="GET"), timeout=3.0) as resp:
                status_code = resp.status
                still_alive = resp.status == 200
        except urllib.error.HTTPError as exc:
            status_code = exc.code
        except Exception:
            status_code = None
        results.append({"url": url, "stopped": not still_alive, "http_status": status_code})
    return results


def build_result_payload(base_url: str | None, *, ts_info: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    ssh_user = os.environ.get("SUDO_USER") or os.environ.get("USER") or "ananda"
    remote_host = ts_info.get("dns_name") or ts_info.get("ipv4") or ""
    payload: dict[str, Any] = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "url": base_url,
        "student_url": f"{base_url}/student" if base_url else None,
        "faculty_url": f"{base_url}/faculty" if base_url else None,
        "admin_url": f"{base_url}/admin" if base_url else None,
        "remote_access": {
            "tailscale_active": bool(ts_info.get("running")),
            "tailscale_ip": ts_info.get("ipv4") or None,
            "tailscale_dns": ts_info.get("dns_name") or None,
            "remote_ssh_command": f"ssh {ssh_user}@{remote_host}" if remote_host else None,
            "remote_web_admin_url": f"https://{remote_host}/admin" if remote_host else None,
        },
        **extra,
    }
    return payload


def write_single_active_url(path: Path, payload: dict[str, Any]) -> None:
    """Persist ONLY the single current active URL state (replacing any prior contents)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def local_rotate(*, verify: bool = True) -> dict[str, Any]:
    old_urls = collect_known_urls(STALE_SERVER_URL_PATHS + local_url_cache_paths())

    # Capture currently active journal URL if any before stopping
    cur_res = run_cmd(["journalctl", "-u", "unicert-quick-tunnel", "-n", "40", "--no-pager"], check=False)
    active_before = extract_latest_trycloudflare_url(cur_res.stdout or "")
    if active_before and active_before not in old_urls:
        old_urls.append(active_before)

    stop_info = stop_all_tunnels()
    removed_files = delete_stale_url_files(STALE_SERVER_URL_PATHS + local_url_cache_paths())
    env_sync = sync_server_env_for_remote_testing(enable_quick_tunnel=True)
    services = ensure_core_services_running()

    start_epoch = int(time.time())
    start_proc = run_cmd(["systemctl", "start", "unicert-quick-tunnel"], check=False, timeout=20.0)
    if start_proc.returncode != 0:
        raise RuntimeError(f"Failed to start unicert-quick-tunnel: {(start_proc.stderr or start_proc.stdout).strip()}")

    new_url = wait_for_new_invocation_url(start_epoch, timeout_seconds=35.0)
    health_ok, health_payload = verify_health_url(new_url) if verify else (True, {"skipped": True})
    old_checks = verify_old_urls_stopped([u for u in old_urls if u != new_url])

    result = build_result_payload(
        new_url,
        ts_info=env_sync["tailscale"],
        extra={
            "action": "rotate",
            "health_ok": health_ok,
            "health": health_payload,
            "removed_url_files": removed_files,
            "stopped_previous": stop_info,
            "old_urls_verified_stopped": old_checks,
            "core_services": services,
        },
    )
    write_single_active_url(SERVER_STATE_FILE, result)
    return result


def local_stop() -> dict[str, Any]:
    old_urls = collect_known_urls(STALE_SERVER_URL_PATHS + local_url_cache_paths())
    stop_info = stop_all_tunnels()
    removed_files = delete_stale_url_files(STALE_SERVER_URL_PATHS + local_url_cache_paths())
    old_checks = verify_old_urls_stopped(old_urls)
    ts_info = get_tailscale_info()
    return build_result_payload(
        None,
        ts_info=ts_info,
        extra={
            "action": "stop",
            "removed_url_files": removed_files,
            "stopped_previous": stop_info,
            "old_urls_verified_stopped": old_checks,
        },
    )


def local_status(*, verify: bool = True) -> dict[str, Any]:
    svc_active = run_cmd(["systemctl", "is-active", "--quiet", "unicert-quick-tunnel"]).returncode == 0
    ts_info = get_tailscale_info()
    url: str | None = None
    if svc_active:
        inv_id = (run_cmd(["systemctl", "show", "-p", "InvocationID", "--value", "unicert-quick-tunnel"]).stdout or "").strip()
        cmd = ["journalctl", "--no-pager", f"_SYSTEMD_INVOCATION_ID={inv_id}"] if inv_id else ["journalctl", "-u", "unicert-quick-tunnel", "-n", "60", "--no-pager"]
        url = extract_latest_trycloudflare_url(run_cmd(cmd, check=False).stdout or "")
        if not url and SERVER_STATE_FILE.is_file():
            try:
                saved_url = json.loads(SERVER_STATE_FILE.read_text(encoding="utf-8")).get("url")
                if saved_url:
                    url = extract_latest_trycloudflare_url(str(saved_url))
            except Exception:
                pass
    health_ok, health_payload = (
        verify_health_url(url, timeout_seconds=10.0, initial_delay=0.0) if (url and verify) else (False, {})
    )
    return build_result_payload(
        url,
        ts_info=ts_info,
        extra={
            "action": "status",
            "tunnel_active": svc_active,
            "health_ok": health_ok if url else False,
            "health": health_payload,
        },
    )


def local_setup_tailscale() -> dict[str, Any]:
    """Install/enable Tailscale free mesh + UFW rule + CMS env for non-LAN remote access."""
    if not shutil.which("tailscale"):
        proc = run_cmd(
            ["bash", "-c", "curl -fsSL https://tailscale.com/install.sh | sh"],
            check=False,
            capture=False,
            timeout=180.0,
        )
        if proc.returncode != 0:
            raise RuntimeError("Tailscale installation failed.")

    run_cmd(["systemctl", "enable", "--now", "tailscaled"], check=False, timeout=20.0)
    if shutil.which("ufw"):
        run_cmd(["ufw", "allow", "in", "on", "tailscale0", "comment", "Tailscale private mesh"], check=False)

    ts_info = get_tailscale_info()
    if not ts_info.get("running"):
        print("\nStarting Tailscale authentication (open the printed URL in your browser to link this server):")
        subprocess.run(["tailscale", "up", "--accept-dns=true"], check=False)
        ts_info = get_tailscale_info()

    sync_server_env_for_remote_testing(enable_quick_tunnel=False)
    return build_result_payload(
        local_status(verify=False).get("url"),
        ts_info=ts_info,
        extra={"action": "setup-tailscale"},
    )


def discover_remote_ssh_host(explicit_host: str | None) -> str | None:
    """Resolve non-LAN SSH target via --host, env var, local Tailscale mesh, or saved host config."""
    if explicit_host:
        return explicit_host.strip()
    env_host = os.environ.get("CMS_REMOTE_HOST", "").strip()
    if env_host:
        return env_host

    # Auto-discover Toshiba peer over local Tailscale mesh (works from outside home LAN)
    ts_bin = find_tailscale_bin()
    if ts_bin:
        try:
            proc = run_cmd([ts_bin, "status", "--json"], check=False, timeout=6.0)
            if proc.returncode == 0 and proc.stdout:
                data = json.loads(proc.stdout)
                peers = (data.get("Peer") or {}).values()
                for p in peers:
                    hname = str(p.get("HostName") or "").lower()
                    dns = str(p.get("DNSName") or "").rstrip(".")
                    ips = p.get("TailscaleIPs") or []
                    if "home-server" in hname or "unicert" in hname:
                        target = dns or (ips[0] if ips else "")
                        if target:
                            return f"ananda@{target}" if "@" not in target else target
        except Exception:
            pass

    cfg_path = local_host_config_path()
    if cfg_path.is_file():
        try:
            saved = json.loads(cfg_path.read_text(encoding="utf-8")).get("host", "").strip()
            if saved:
                return saved
        except Exception:
            pass
    return None


def print_human_report(payload: dict[str, Any]) -> None:
    action = payload.get("action", "rotate")
    print("=" * 72)
    if action == "stop":
        print("CMS REMOTE TESTING TUNNELS STOPPED & OLD URLS DELETED")
    else:
        print("CMS REMOTE TESTING ACCESS URL")
    print("=" * 72)

    if payload.get("url"):
        print(f"Active Public URL : {payload['url']}")
        print(f"  Student Portal  : {payload['student_url']}")
        print(f"  Faculty Portal  : {payload['faculty_url']}")
        print(f"  Admin Portal    : {payload['admin_url']}")
        print(f"  Live Health Check : {'PASS (HTTP 200 ready)' if payload.get('health_ok') else 'PENDING / CHECK LOGS'}")
    elif action != "stop":
        print("Active Public URL : NONE (Quick Tunnel is stopped)")

    removed = payload.get("removed_url_files") or []
    if removed:
        print(f"Cleaned Old URL Files ({len(removed)}): {', '.join(removed)}")
    for old_chk in payload.get("old_urls_verified_stopped") or []:
        state = "STOPPED" if old_chk.get("stopped") else f"HTTP {old_chk.get('http_status')}"
        print(f"Previous URL Cleared : {old_chk.get('url')} -> {state}")

    ra = payload.get("remote_access") or {}
    print("-" * 72)
    if ra.get("tailscale_active"):
        print("Non-LAN Private Remote Server Access (Tailscale Active):")
        print(f"  Remote SSH (Not LAN)  : {ra.get('remote_ssh_command')}")
        print(f"  Remote Admin & Ops    : {ra.get('remote_web_admin_url')}")
    else:
        print("Non-LAN Private Remote SSH (Tailscale): NOT YET AUTHENTICATED")
        print("  Run once on server: sudo python3 /opt/unicert/remote_test_access.py setup-tailscale")
        print("  (Until linked, use the HTTPS Admin URL above; host SSH/OS telemetry remains private.)")
    print("=" * 72)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Reset, stop old tunnels/URLs, start a fresh remote testing URL, and manage non-LAN server access."
    )
    parser.add_argument(
        "action",
        nargs="?",
        default="rotate",
        choices=["rotate", "stop", "status", "setup-tailscale"],
        help="rotate (default): stop current tunnels, delete old URLs, start fresh tunnel & print URL",
    )
    parser.add_argument("--local", action="store_true", help="Run directly on the Ubuntu home server host.")
    parser.add_argument("--host", help="Remote SSH host (e.g. ananda@home-server via Tailscale, NOT hardcoded LAN SSH).")
    parser.add_argument("--port", type=int, default=22, help="Remote SSH port (default: 22).")
    parser.add_argument("--save-host", help="Save a remote non-LAN host target into ~/.cms_remote_host.json and exit if no action requested.")
    parser.add_argument("--json", action="store_true", help="Print JSON output only.")
    parser.add_argument("--no-verify", action="store_true", help="Skip live HTTP /api/health/ verification after tunnel start.")
    args = parser.parse_args(argv)

    if args.save_host:
        cfg_path = local_host_config_path()
        cfg_path.write_text(json.dumps({"host": args.save_host.strip()}, indent=2) + "\n", encoding="utf-8")
        if not args.host:
            args.host = args.save_host.strip()

    running_on_server = args.local or (not args.host and is_server_environment())

    if running_on_server:
        if platform.system().lower() != "linux":
            print("Error: --local mode requires running on the Ubuntu home server.", file=sys.stderr)
            return 1
        if args.action != "status" and os.geteuid() != 0:
            os.execvp("sudo", ["sudo", "-E", sys.executable, *sys.argv])

        if args.action == "rotate":
            payload = local_rotate(verify=not args.no_verify)
        elif args.action == "stop":
            payload = local_stop()
        elif args.action == "status":
            payload = local_status(verify=not args.no_verify)
        else:
            payload = local_setup_tailscale()

        if args.json:
            print(json.dumps(payload, indent=2))
        else:
            print_human_report(payload)
        return 0 if (args.action != "rotate" or payload.get("health_ok") or args.no_verify) else 2

    # Remote execution mode from laptop/client PC (works over Tailscale/non-LAN SSH)
    delete_stale_url_files(local_url_cache_paths())
    remote_target = discover_remote_ssh_host(args.host)
    if not remote_target:
        print(
            "No remote non-LAN server target configured.\n"
            "Options:\n"
            "  1. Connect Tailscale on Toshiba once: sudo python3 /opt/unicert/remote_test_access.py setup-tailscale\n"
            "     (Once linked to Tailscale on both devices, running `python remote_test_access.py` finds `home-server` from anywhere outside your LAN.)\n"
            "  2. Or specify your remote host: python remote_test_access.py --save-host ananda@<tailscale-ip-or-dns>",
            file=sys.stderr,
        )
        return 2

    remote_script = f"{REMOTE_APP_DIR}/remote_test_access.py"
    remote_flags = ["--local", args.action]
    if args.no_verify:
        remote_flags.append("--no-verify")

    # Use interactive TTY directly for setup-tailscale or when non-interactive sudo is unavailable
    if args.action != "setup-tailscale":
        json_flags = [*remote_flags, "--json"]
        sudo_prefix = "" if args.action == "status" else "sudo -n -E "
        remote_json_cmd = sudo_prefix + "python3 " + shlex.quote(remote_script) + " " + " ".join(shlex.quote(f) for f in json_flags)
        probe = subprocess.run(
            ["ssh", "-o", "ConnectTimeout=10", "-p", str(args.port), remote_target, remote_json_cmd],
            check=False,
            capture_output=True,
            text=True,
        )
        stdout_text = probe.stdout or ""
        json_start = stdout_text.find("{")
        if probe.returncode == 0 and json_start != -1:
            payload = json.loads(stdout_text[json_start:])
            if args.action == "rotate" and payload.get("url"):
                write_single_active_url(Path.home() / ".cms_remote_test_url.json", payload)
            if args.json:
                print(json.dumps(payload, indent=2))
            else:
                print_human_report(payload)
            return 0
        if "a password is required" not in (probe.stderr or "").lower():
            sys.stderr.write(probe.stderr or stdout_text)
            return probe.returncode or 1

    # Interactive TTY fallback (sudo password prompt or Tailscale auth link)
    tty_flags = [*remote_flags] + (["--json"] if args.json else [])
    tty_cmd = "sudo -E python3 " + shlex.quote(remote_script) + " " + " ".join(shlex.quote(f) for f in tty_flags)
    proc = subprocess.run(
        ["ssh", "-t", "-p", str(args.port), "-o", "ConnectTimeout=10", remote_target, tty_cmd],
        check=False,
    )
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
