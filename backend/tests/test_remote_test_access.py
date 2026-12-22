"""Tests for standalone remote testing URL manager (`remote_test_access.py`) and Tailscale mesh guards."""

from __future__ import annotations

import base64
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest
from django.test import override_settings
from rest_framework.test import APIClient

from tests.helpers import create_mfa_admin


def _load_remote_test_module():
    script_path = Path(__file__).resolve().parents[2] / "remote_test_access.py"
    spec = importlib.util.spec_from_file_location("remote_test_access", script_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_remote_test_access_clears_old_urls_stops_tunnels_and_stores_single_url(tmp_path: Path) -> None:
    mod = _load_remote_test_module()

    old_json = tmp_path / "remote_test_url.json"
    old_txt = tmp_path / "remote_test_urls.txt"
    old_cache = tmp_path / ".remote_test_url.json"
    old_json.write_text('{"url": "https://old-one-test.trycloudflare.com"}\n', encoding="utf-8")
    old_txt.write_text("https://older-two-test.trycloudflare.com\n", encoding="utf-8")
    old_cache.write_text("https://old-cache-test.trycloudflare.com\n", encoding="utf-8")

    # Collect existing URLs, then delete stale files
    collected = mod.collect_known_urls([old_json, old_txt, old_cache])
    assert collected == [
        "https://old-one-test.trycloudflare.com",
        "https://older-two-test.trycloudflare.com",
        "https://old-cache-test.trycloudflare.com",
    ]
    removed = mod.delete_stale_url_files([old_json, old_txt, old_cache])
    assert len(removed) == 3
    assert not old_json.exists()
    assert not old_txt.exists()
    assert not old_cache.exists()

    # Single active URL replaces file cleanly (never appends history)
    mod.write_single_active_url(old_json, {"url": "https://fresh-new-tunnel.trycloudflare.com"})
    saved = json.loads(old_json.read_text(encoding="utf-8"))
    assert saved["url"] == "https://fresh-new-tunnel.trycloudflare.com"
    assert "old-one-test" not in old_json.read_text(encoding="utf-8")

    # Stop all tunnels terminates stray cloudflared PIDs cleanly
    with mock.patch.object(mod, "run_cmd") as m_run, mock.patch.object(
        mod, "find_running_cloudflared_pids", side_effect=[[4242], [], [], []]
    ), mock.patch.object(mod.os, "kill") as m_kill:
        m_run.return_value = subprocess.CompletedProcess([], 0, stdout="", stderr="")
        stop_res = mod.stop_all_tunnels()
    assert stop_res["stopped_orphan_pids"] == [4242]
    assert stop_res["remaining_pids"] == []
    m_kill.assert_called_once()

    # Extract only the latest URL from fresh output
    sample_journal = (
        "INF Requesting new quick Tunnel on trycloudflare.com...\n"
        "INF |  https://fresh-alpha-beta-gamma.trycloudflare.com  |\n"
    )
    assert mod.extract_latest_trycloudflare_url(sample_journal) == "https://fresh-alpha-beta-gamma.trycloudflare.com"


def test_remote_test_access_env_upsert_and_tailscale_discovery(tmp_path: Path) -> None:
    mod = _load_remote_test_module()
    env_file = tmp_path / "unicert.env"
    env_file.write_text("# header comment\nDJANGO_SECRET_KEY=keep-me\nENABLE_QUICK_TUNNEL=false\n", encoding="utf-8")

    changed = mod.upsert_env_vars(env_file, {"ENABLE_QUICK_TUNNEL": "true", "ENABLE_TAILSCALE": "true"})
    assert changed is True
    content = env_file.read_text(encoding="utf-8")
    assert "# header comment" in content
    assert "DJANGO_SECRET_KEY=keep-me" in content
    assert "ENABLE_QUICK_TUNNEL=true" in content
    assert "ENABLE_TAILSCALE=true" in content

    # Remote host resolution finds Tailscale peer automatically without hardcoded LAN IP
    ts_payload = {
        "Peer": {
            "node-1": {
                "HostName": "home-server",
                "DNSName": "home-server.tailnet-abc.ts.net.",
                "TailscaleIPs": ["100.88.77.66"],
            }
        }
    }
    with mock.patch.object(mod.shutil, "which", return_value="/usr/bin/tailscale"), mock.patch.object(
        mod, "run_cmd", return_value=subprocess.CompletedProcess([], 0, stdout=json.dumps(ts_payload), stderr="")
    ):
        assert mod.discover_remote_ssh_host(None) == "ananda@home-server.tailnet-abc.ts.net"

    # Cloudflare DoH DNS answer parsing avoids local OS negative NXDOMAIN caching
    fake_doh = json.dumps({"Answer": [{"type": 1, "data": "104.16.230.132"}]}).encode("utf-8")
    fake_resp = mock.MagicMock()
    fake_resp.read.return_value = fake_doh
    fake_cm = mock.MagicMock()
    fake_cm.__enter__.return_value = fake_resp
    with mock.patch.object(mod.urllib.request, "urlopen", return_value=fake_cm):
        assert mod.wait_for_cloudflare_dns("example-test.trycloudflare.com", timeout_seconds=2.0) == ["104.16.230.132"]


@pytest.mark.django_db
def test_tailscale_direct_cidr_allowed_for_admin_while_cloudflare_cgnat_blocked() -> None:
    admin, _ = create_mfa_admin(username="ts_adm", password="StrongAdm!2026")
    c_adm = APIClient()
    c_adm.force_authenticate(user=admin)

    with override_settings():
        os.environ["OPS_ALLOWED_CIDRS"] = "100.64.0.0/10"
        try:
            # Direct peer over WireGuard/Tailscale (no CF-Connecting-IP header) is permitted
            ok_resp = c_adm.get("/api/admin/server-ops/telemetry/", REMOTE_ADDR="100.88.77.66")
            assert ok_resp.status_code == 200

            # Request arriving via Cloudflare Quick Tunnel is ALWAYS blocked even if CGNAT IP appears
            cf_resp = c_adm.get(
                "/api/admin/server-ops/telemetry/",
                REMOTE_ADDR="127.0.0.1",
                HTTP_CF_CONNECTING_IP="100.88.77.66",
            )
            assert cf_resp.status_code == 403
        finally:
            os.environ.pop("OPS_ALLOWED_CIDRS", None)


def test_enable_tailscale_production_settings_toggle() -> None:
    env_base = os.environ.copy()
    env_base["DJANGO_SECRET_KEY"] = "test-secret-ts-check"
    env_base["MASTER_KEY_ENCRYPTION_KEY_B64"] = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")
    env_base["DATABASE_URL"] = "postgresql://u:p@127.0.0.1:5432/db"
    code = (
        "import importlib, config.settings.production as p; "
        "importlib.reload(p); "
        "print('.ts.net' in p.ALLOWED_HOSTS, 'https://*.ts.net' in p.CSRF_TRUSTED_ORIGINS)"
    )
    res_off = subprocess.run([sys.executable, "-c", code], env={**env_base, "ENABLE_TAILSCALE": "false"}, capture_output=True, text=True, check=True)
    assert res_off.stdout.strip().endswith("False False")

    res_on = subprocess.run([sys.executable, "-c", code], env={**env_base, "ENABLE_TAILSCALE": "true"}, capture_output=True, text=True, check=True)
    assert res_on.stdout.strip().endswith("True True")
