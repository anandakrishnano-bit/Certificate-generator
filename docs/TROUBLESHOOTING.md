# U-CERT Troubleshooting Guide (Ubuntu Server & Cloudflare Quick Tunnel)

## 1. Nginx Returns `502 Bad Gateway` or `503 Service Unavailable`
- **Check if `unicert-web` (Gunicorn) is running:**
  ```bash
  ucert-ctl status
  journalctl -u unicert-web -n 100 --no-pager
  ```
- **Check health probe directly:**
  ```bash
  curl -i -H "X-Forwarded-Proto: https" http://127.0.0.1:8000/api/health/
  ```
- **Common causes:** PostgreSQL hasn't started or password mismatch in `/etc/unicert/unicert.env`; syntax or missing env key (`DJANGO_SECRET_KEY`, `MASTER_KEY_ENCRYPTION_KEY_B64`); frontend build missing at `/opt/unicert/frontend/dist`.

## 2. `400 Bad Request` (`DisallowedHost`) or `403 CSRF Verification Failed` Over Quick Tunnel
- **Cause:** `ENABLE_QUICK_TUNNEL` is still `false` in `/etc/unicert/unicert.env`, so Django rejects `https://<random>.trycloudflare.com`.
- **Fix:**
  ```bash
  grep ENABLE_QUICK_TUNNEL /etc/unicert/unicert.env
  # Ensure ENABLE_QUICK_TUNNEL=true when using trycloudflare.com
  sudo systemctl restart unicert-web
  ```
- **On Private LAN:** Ensure the Toshiba's current LAN IP (from `hostname -I`) is included in `DJANGO_ALLOWED_HOSTS`, `CORS_ALLOWED_ORIGINS`, and `CSRF_TRUSTED_ORIGINS`.

## 3. Quick Tunnel URL Does Not Appear (`ucert-ctl tunnel-url` fails)
- **Inspect tunnel logs:**
  ```bash
  journalctl -u unicert-quick-tunnel -n 100 --no-pager
  ```
- **Common causes:** No outbound internet / DNS (`1.1.1.1`) on the Toshiba; `cloudflared` blocked by corporate/ISP firewall on QUIC UDP `7844` or TCP `7844`; or `nginx` loopback listener (`127.0.0.1:8080`) wasn't loaded (`sudo nginx -t && sudo systemctl reload nginx`).
- **Remember:** Each restart generates a brand-new `trycloudflare.com` URL; re-run `ucert-ctl tunnel-url` and share the new link.

## 4. `413 Payload Too Large` or Upload Timeouts
- Nginx caps request bodies at `15M` (`client_max_body_size 15M`), matching Django limits (`15 MB` Excel, `10 MB` PDF template, `5 MB` attachments). Compress oversized images in PDF templates before upload.
- If a batch upload or PDF generation times out over slow Wi-Fi through Quick Tunnel, use the async **Queue Background Batch Job** button rather than synchronous calls.

## 5. `429 Too Many Requests` (Rate Limited / Account Lockout)
- **Login rate limit:** Nginx limits `/api/auth/` to `15 requests/minute` per visitor IP; Django locks accounts after `5` failed logins (`LOGIN_LOCKOUT_SECONDS=300`). Wait 5 minutes or verify Nginx is reading `CF-Connecting-IP` only on `127.0.0.1:8080` so Quick Tunnel visitors aren't sharing a single `127.0.0.1` bucket.

## 6. Background Jobs Stuck in `QUEUED` or `PROCESSING`
- **Check worker service & logs:**
  ```bash
  systemctl status unicert-worker
  journalctl -u unicert-worker -n 80 --no-pager
  ```
- Verify `WORKER_MODE=external` in `/etc/unicert/unicert.env`. Stale jobs past `timeout_seconds` automatically recover to `RETRYING` (up to `max_attempts`) or can be manually retried via **Administrator Portal → Home Server Ops → Retry Job**.

## 7. Server Ops Dashboard Returns `403 Forbidden`
- **Host CPU/RAM Telemetry, Live SSH Logs & Reboot/Shutdown:** Intentionally restricted to Private LAN (`192.168.x.x` / `10.x.x.x`) via `IsPrivateLanAdmin` and blocked over `CF-Connecting-IP` / public internet. Connect over LAN HTTPS (`https://home-server.local/`) for full hardware ops.
- **Host Power Controls Disabled Error:** Set `ALLOW_WEB_POWER_OPS=true` in `/etc/unicert/unicert.env` on the LAN server and run `sudo systemctl restart unicert-web` (never enable this on untrusted public hosts).

## 8. High Memory Usage on 4 GB RAM Laptop
- Inspect active processes via `free -h` and `ps aux --sort=-%mem | head -n 15`.
- Confirm swap (`swapon --show`) is active (`2G /swapfile`) and PostgreSQL tuning (`shared_buffers = 256MB`) is loaded. Restart worker cleanly if a huge Excel import spiked RSS: `sudo systemctl restart unicert-worker`.
