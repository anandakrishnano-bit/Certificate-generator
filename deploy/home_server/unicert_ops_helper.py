#!/usr/bin/env python3
"""Minimal root-owned UNIX domain socket daemon for strictly allowlisted host ops.

Replaces sudoers access from Gunicorn (`unicert-web.service`), allowing the web process
to run with `NoNewPrivileges=true` and filesystem confinement. Only accepts exact,
predefined operations and verifies `ALLOW_WEB_POWER_OPS` directly from the root-owned
environment file rather than trusting payloads from the web process.
"""

from __future__ import annotations

import json
import os
import socket
import struct
import subprocess
import sys
from pathlib import Path
from typing import Any

DEFAULT_SOCKET_PATH = "/run/unicert-ops/control.sock"
DEFAULT_ENV_FILE = "/etc/unicert/unicert.env"
MAX_PAYLOAD_BYTES = 4096

ALLOWED_SYSTEMCTL_COMMANDS: dict[str, list[str]] = {
    "start_worker": ["/bin/systemctl", "start", "unicert-worker"],
    "stop_worker": ["/bin/systemctl", "stop", "unicert-worker"],
    "restart_worker": ["/bin/systemctl", "restart", "unicert-worker"],
    "restart_web": ["/bin/systemctl", "restart", "unicert-web"],
    "reload_nginx": ["/bin/systemctl", "reload", "nginx"],
    "restart_db": ["/bin/systemctl", "restart", "postgresql"],
    "reboot": ["/bin/systemctl", "reboot"],
    "poweroff": ["/bin/systemctl", "poweroff"],
}

ALLOWED_SMART_DEVICES = ("/dev/sda", "/dev/nvme0n1", "/dev/vda")


def read_env_flag(env_path: str | Path, key: str) -> bool:
    """Read a boolean flag independently from the root-owned environment file."""
    path = Path(env_path)
    if not path.is_file():
        return False
    try:
        for raw_line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == key:
                return v.strip().strip('"').strip("'").lower() == "true"
    except OSError:
        return False
    return False


def handle_ops_request(
    payload: dict[str, Any],
    *,
    env_file: str | Path = DEFAULT_ENV_FILE,
    runner=subprocess.run,
) -> dict[str, Any]:
    """Validate and execute one strictly allowlisted control or SMART probe request."""
    if not isinstance(payload, dict):
        return {"ok": False, "detail": "Invalid request payload."}

    op = str(payload.get("op", "")).strip().lower()
    if op == "smartctl":
        dev = str(payload.get("device", "")).strip()
        if dev not in ALLOWED_SMART_DEVICES:
            return {"ok": False, "detail": "Device path not permitted.", "smart_status": "unavailable"}
        try:
            proc = runner(
                ["/usr/sbin/smartctl", "-H", dev],
                capture_output=True,
                text=True,
                timeout=3.0,
                shell=False,
            )
            out = (proc.stdout or proc.stderr or "").strip()
            if "PASSED" in out:
                smart_status = "PASSED"
            elif "FAILED" in out:
                smart_status = "FAILED"
            elif proc.returncode == 0:
                smart_status = "OK"
            else:
                smart_status = "unavailable"
            return {"ok": smart_status != "unavailable", "smart_status": smart_status}
        except Exception:
            return {"ok": False, "detail": "SMART probe failed.", "smart_status": "unavailable"}

    if op == "control":
        action = str(payload.get("action", "")).strip().lower()
        cmd = ALLOWED_SYSTEMCTL_COMMANDS.get(action)
        if not cmd:
            return {"ok": False, "detail": "Unsupported control action."}

        # Independently enforce root-owned env flag for host power actions regardless of caller payload
        if action in ("reboot", "poweroff"):
            env_enabled = read_env_flag(env_file, "ALLOW_WEB_POWER_OPS")
            if not (env_enabled and bool(payload.get("allow_host_power", False))):
                return {"ok": False, "detail": "Host power operations are disabled in server configuration."}

        try:
            proc = runner(cmd, capture_output=True, text=True, timeout=15.0, shell=False)
            if proc.returncode == 0:
                return {"ok": True, "detail": f"Action '{action}' completed."}
            return {"ok": False, "detail": f"Action '{action}' could not be completed on the server."}
        except Exception:
            return {"ok": False, "detail": f"Action '{action}' could not be completed on the server."}

    return {"ok": False, "detail": "Unsupported operation."}


def _serve_connection(conn: socket.socket, env_file: str) -> None:
    try:
        conn.settimeout(5.0)
        if hasattr(socket, "SO_PEERCRED"):
            try:
                creds = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
                pid, uid, gid = struct.unpack("3i", creds)
                _ = (pid, uid, gid)
            except OSError:
                pass
        chunks: list[bytes] = []
        total = 0
        while total < MAX_PAYLOAD_BYTES:
            data = conn.recv(MAX_PAYLOAD_BYTES - total)
            if not data:
                break
            chunks.append(data)
            total += len(data)
            if b"\n" in data:
                break
        raw = b"".join(chunks).split(b"\n", 1)[0].strip()
        if not raw or len(raw) > MAX_PAYLOAD_BYTES:
            resp = {"ok": False, "detail": "Empty or oversized control request."}
        else:
            req = json.loads(raw.decode("utf-8"))
            resp = handle_ops_request(req, env_file=env_file)
    except Exception:
        resp = {"ok": False, "detail": "Malformed control request."}
    try:
        conn.sendall((json.dumps(resp) + "\n").encode("utf-8"))
    except OSError:
        pass
    finally:
        conn.close()


def serve_forever() -> int:
    env_file = os.environ.get("UNICERT_ENV_FILE", DEFAULT_ENV_FILE)
    sock_path = os.environ.get("UNICERT_OPS_SOCKET", DEFAULT_SOCKET_PATH)

    if os.environ.get("LISTEN_FDS") == "1":
        srv = socket.fromfd(3, socket.AF_UNIX, socket.SOCK_STREAM)
    else:
        sock_p = Path(sock_path)
        sock_p.parent.mkdir(parents=True, exist_ok=True)
        if sock_p.exists():
            sock_p.unlink()
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.bind(str(sock_p))
        os.chmod(str(sock_p), 0o660)
    srv.listen(16)
    while True:
        conn, _ = srv.accept()
        _serve_connection(conn, env_file=env_file)


if __name__ == "__main__":
    sys.exit(serve_forever())
