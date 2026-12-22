# Cloudflare Quick Tunnel Setup, Usage & Limitations Guide

CMS supports **Cloudflare Quick Tunnels (`trycloudflare.com`)** for **₹0 free temporary public HTTPS testing** — no paid domain, DNS setup, or Cloudflare account required.

> **Important Notices Before Enabling:**
> 1. **Explicit Approval Required:** Quick Tunnel is **stopped and disabled by default**. Do not run it until local LAN testing succeeds and you intentionally choose to share temporary public test access.
> 2. **Ephemeral URLs Only:** Every time `unicert-quick-tunnel` starts, restarts, or reconnects after an ISP drop, Cloudflare generates a **new random `https://<random-words>.trycloudflare.com` URL**. Never print or rely on it as a permanent URL or production SLA.
> 3. **Testing Data Only:** Only expose synthetic test data. Never use Quick Tunnels for production institutional records.

---

## 1. Security Design (Reverse Proxy Isolation)
```text
Internet Tester (HTTPS)
   │
   ▼  Cloudflare Edge (trusted TLS cert)
[Outbound-Only] cloudflared (`unicert-quick-tunnel.service`)
   │  http://127.0.0.1:8080 (loopback ONLY)
   ▼
Nginx Reverse Proxy (`nginx_lan.conf`)
   ├─ Enforces `client_max_body_size 15M` (uploads)
   ├─ Enforces rate limits (`60r/m` `burst=20` auth, `20r/s` API) using real visitor IP (`CF-Connecting-IP`)
   ├─ Applies HSTS / CSP / X-Frame-Options headers
   └─ Serves `/assets/` & proxies `/api/` -> Gunicorn (`127.0.0.1:8000`) -> PostgreSQL (`127.0.0.1:5432`)
```
- **Nothing opens inbound on your router:** No router port forwarding is created.
- **No direct DB or backend exposure:** `cloudflared` targets **Nginx** on loopback `127.0.0.1:8080` — never PostgreSQL (`5432`) or Gunicorn (`8000`).
- **Host Controls Stay Blocked Publicly:** `IsPrivateLanAdmin` inspects `CF-Connecting-IP` and automatically blocks (`/api/admin/server-ops/telemetry/`, `/logs/`, `/control/`) with `403 Forbidden` whenever traffic arrives through Cloudflare Quick Tunnel.
- **Application Security Stays Full-Strength:** Authentication, RBAC, CSRF protection, rate limiting, and hash-chained audit logs remain strictly active.

---

## 2. One-Time Installation (When Ready to Test Publicly)

### Step 1: Install Official `cloudflared` Binary (Free)
```bash
sudo bash /opt/unicert/deploy/home_server/install_cloudflared.sh
```
This downloads the official Cloudflare `.deb` binary for Ubuntu `amd64` without starting any tunnel.

### Step 2: Enable Quick Tunnel Host Matching in `/etc/unicert/unicert.env`
Edit `/etc/unicert/unicert.env`:
```bash
sudo nano /etc/unicert/unicert.env
```
Change:
```ini
ENABLE_QUICK_TUNNEL=true
```
*(When `ENABLE_QUICK_TUNNEL=true`, `config/settings/production.py` adds `.trycloudflare.com` to `ALLOWED_HOSTS` and `https://*.trycloudflare.com` to `CSRF_TRUSTED_ORIGINS` and `CORS_ALLOWED_ORIGINS`.)*

Reload Nginx and restart Gunicorn so the updated Nginx config and env setting take effect:
```bash
sudo nginx -t && sudo systemctl reload nginx
sudo systemctl restart unicert-web
```

---

## 3. Managing the Tunnel & Reading the Live URL

- **Start the temporary Quick Tunnel & view the generated URL:**
  ```bash
  sudo ucert-ctl tunnel-start
  ```
- **Display the current `trycloudflare.com` URL anytime:**
  ```bash
  ucert-ctl tunnel-url
  ```
  Example output:
  ```text
  Active Temporary Quick Tunnel URL: https://random-example-words.trycloudflare.com
    Student Portal: https://random-example-words.trycloudflare.com/student
    Faculty Portal: https://random-example-words.trycloudflare.com/faculty
    Admin Portal:   https://random-example-words.trycloudflare.com/admin
  WARNING: Ephemeral trycloudflare.com URLs are temporary and will change after restart or reconnection.
  ```
- **Restart (generates a fresh random URL):**
  ```bash
  sudo ucert-ctl tunnel-restart
  ```
- **Stop & close public access immediately (recommended after every test session):**
  ```bash
  sudo ucert-ctl tunnel-stop
  ```
  To also disable `.trycloudflare.com` host acceptance in Django when done testing publicly, set `ENABLE_QUICK_TUNNEL=false` in `/etc/unicert/unicert.env` and run `sudo systemctl restart unicert-web`.

*(Optional reboot persistence — only if explicitly desired during an active multi-day remote test window: `sudo systemctl enable unicert-quick-tunnel`, though note the URL will still change on reboot!)*

---

## 4. Compatibility & Quick Tunnel Limitations

| Feature | Compatibility via Quick Tunnel | Technical Notes & Limitations |
|---|---|---|
| **Three Portals (`/student`, `/faculty`, `/admin`)** | Fully compatible | Quick Tunnels issue **one single hostname** (no wildcard `student.*` subdomains). CMS automatically resolves portal context by path (`/student`, `/faculty`, `/admin`). |
| **File Uploads (Master Excel <= 15 MB, Templates <= 10 MB, Attachments <= 5 MB)** | Compatible | Cloudflare Free Quick Tunnels permit up to 100 MB per request, safely above CMS's 15 MB Nginx/Django limits. Large uploads over slow residential Wi-Fi upstream may hit the 60s/90s Nginx timeouts. |
| **PDF Downloads & Live Previews** | Compatible | Served cleanly over HTTPS through Nginx and Django's authenticated `/download/` endpoints with `Content-Type: application/pdf`. |
| **Single & Batch PDF Generation** | Compatible | Single PDFs finish within ~1s. Large batch PDFs (`POST /api/faculty/requests/batch-generate-job/`) execute asynchronously via `unicert-worker`, avoiding Cloudflare's ~100-second HTTP proxy request timeout. |
| **Cookies, CSRF & Rate Limits** | Compatible | Cloudflare terminates HTTPS and Nginx passes `X-Forwarded-Proto: https` + real visitor `CF-Connecting-IP` so `Secure` session cookies, CSRF validation, and per-visitor rate limits work cleanly. |
| **SLA, Uptime & Tunnel Drops** | Best-effort / Unstable | Cloudflare states Quick Tunnels are **not** for production, carry **no uptime guarantee**, may rate-limit heavy traffic, and change URLs on every process restart or network drop. |
| **Remote Server Operations** | App Services Only | Authenticated Admins can view metrics/incidents/jobs and restart `unicert-worker`/`unicert-web` over Quick Tunnel, while Host CPU telemetry, SSH logs, and OS shutdown remain blocked (`403`) on public IPs. |

---

## 5. Standalone Remote Testing & Non-LAN Access Script (`remote_test_access.py`)

For temporary testing environments where you want one command that stops all previous Quick Tunnel instances, deletes stale cached URLs, starts a fresh verified HTTPS URL, and gives non-LAN access to the home server (without relying on LAN SSH when away from home Wi-Fi):

- **Reset old URLs, stop running tunnels, start a fresh tested tunnel, and output the active URLs:**
  ```bash
  # On the Toshiba home server directly:
  python3 /opt/unicert/remote_test_access.py

  # Or from your remote laptop/PC outside the home LAN (via Tailscale):
  python remote_test_access.py
  ```
- **Stop all active tunnels & delete all saved URL state files immediately:**
  ```bash
  python3 /opt/unicert/remote_test_access.py stop
  ```
- **Configure non-LAN private SSH & full Admin Home Server Ops (Tailscale free mesh):**
  ```bash
  sudo python3 /opt/unicert/remote_test_access.py setup-tailscale
  ```
  Once linked on Toshiba and your laptop/phone, you can SSH cleanly from any external network without port forwarding or public SSH exposure, and Admin **Home Server Ops** works securely over the encrypted `100.64.0.0/10` WireGuard interface while staying `403 Forbidden` on public `trycloudflare.com` visitors.
