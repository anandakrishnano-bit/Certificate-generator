# CMS Security Configuration Review

**Review Date:** 2026-12-22  
**Scope Reviewed:** Django settings (`backend/config/settings/*`), Gunicorn/systemd (`deploy/systemd/*`), Nginx reverse proxy (`deploy/home_server/*`), firewall/SSH/PostgreSQL/chrony/logrotate configs, CI workflow (`.github/workflows/ci_deploy.yml`), and Vite build config (`frontend/vite.config.ts`).

---

## 1. Django Security Configuration Audit (`base.py`, `production.py`, `testing.py`)

| Control | Observed Implementation | Finding / Assessment |
| --- | --- | --- |
| **Debug & Secrets** | `production.py`: `DEBUG = os.environ.get("DJANGO_DEBUG", "False").lower() == "true"`; fails startup if `SECRET_KEY` or encryption key (`MASTER_KEY_ENCRYPTION_KEY_B64` / `MASTER_KEYRING_JSON`) is empty. Production env loader ignores local overrides when system env is loaded; private object storage properties on `PrivateObjectStorage` read dynamically. | **Strong.** Keep `DJANGO_DEBUG=False` in `/etc/unicert/unicert.env`. (`manage.py check --deploy` exits `0`, `0` silenced.) |
| **Session & Cookies** | `base.py`: `SESSION_ENGINE = "db"`, host-only cookies (`SESSION_COOKIE_DOMAIN = None`, `CSRF_COOKIE_DOMAIN = None`), `SESSION_COOKIE_HTTPONLY = True`, `SameSite = "Lax"`, 30-min sliding timeout (`SESSION_COOKIE_AGE = 1800`, `SESSION_SAVE_EVERY_REQUEST = True`). `production.py`: `SESSION_COOKIE_SECURE = True`, `CSRF_COOKIE_SECURE = True`. | **Strong.** `CSRF_COOKIE_HTTPONLY` stays default `False` intentionally so SPA JS reads CSRF tokens for double-submit headers, mitigated by host-only scoping and strict `script-src 'self'` CSP. |
| **HTTPS / HSTS / Proxy SSL** | `production.py`: `SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")`, `SECURE_SSL_REDIRECT = True`, `SECURE_HSTS_SECONDS = 31536000`, `INCLUDE_SUBDOMAINS = True`, `PRELOAD = True`. | **LAN Caveat:** Self-signed LAN TLS (`/etc/ssl/unicert/home-server.crt`) produces browser trust prompts on direct LAN access unless an institutional internal CA/ACME cert is deployed. Nginx `location /assets/` repeats all response security headers cleanly (`VULN-CFG-01` fixed). |
| **CORS & CSRF** | `production.py`: Uses strict regex `CORS_ALLOWED_ORIGIN_REGEXES = [r"^https://[a-zA-Z0-9-]+\.trycloudflare\.com$"]` and restricts wildcard `ALLOWED_HOSTS`/`CSRF_TRUSTED_ORIGINS` only to `ENABLE_QUICK_TUNNEL=true`. | **Strong.** Keep `ENABLE_QUICK_TUNNEL=false` outside explicitly approved Quick Tunnel test windows. |
| **Security Headers & CSP** | `middleware.py`: `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, `Permissions-Policy: camera=(), microphone=(), geolocation=()`, `/api/` `Cache-Control: no-store`, and `Content-Security-Policy` (`script-src 'self'`, `frame-ancestors 'none'`). `style-src 'self' 'unsafe-inline'` remains enabled to support React/Bootstrap inline style props. | **Strong (with noted `style-src 'unsafe-inline'`).** |
| **Password Hashing & Lockout** | `base.py`: Exclusively `Argon2PasswordHasher`, 8+ char validators (`UserAttributeSimilarityValidator`, `CommonPasswordValidator`, `NumericPasswordValidator`). `LOGIN_MAX_FAILURES = 10` consecutive errors, `LOGIN_LOCKOUT_SECONDS = 300`. | **Good.** Enforces strict 10-consecutive-error lockout (reset immediately upon valid login) and `60r/m` (`burst=20`) Nginx auth floor; consider `12+` char minimum prior to university production handoff. |
| **Database Config** | `production.py`: PostgreSQL via `psycopg`, `CONN_MAX_AGE = 60`, `CONN_HEALTH_CHECKS = True`, `statement_timeout = 15000 ms`. Optional `DEV_SQLITE_PATH` supported solely in `development.py` for isolated local E2E testing. | **Locally Verified for config; PostgreSQL runtime parity pending Toshiba staging verification.** |

---

## 2. Toshiba Home Server Deployment Architecture (`deploy/home_server/` & `deploy/systemd/`)

| Component | Configuration Summary | Security & Operations Findings |
| --- | --- | --- |
| **Nginx Reverse Proxy** (`nginx_lan.conf`, `nginx_unicert_routes.snippet`) | Listens on `80 -> 301 https`, `443 ssl http2`, and loopback `127.0.0.1:8080` for Quick Tunnel. Strips `CF-Connecting-IP` on LAN (`set $clean_cf_ip ""`), sets it strictly from `127.0.0.1` on tunnel listener, blocks `.git`/`.env`/`wp-*`/`private_storage`, limits bodies to `15M`, rate-limits `/api/auth/` and `/api/`, and repeats security headers inside `location /assets/`. | **`VULN-CFG-01` Fixed.** Verify `nginx -t` and response headers on live Toshiba staging. |
| **Privilege Isolation & Socket Ops Helper** (`unicert-web.service`, `unicert-worker.service`, `unicert-ops.socket`, `unicert-ops.service`, `unicert_ops_helper.py`) | **REMEDIATED (`VULN-CFG-03`):** Eliminated `/etc/sudoers.d/unicert-ops` and all `sudo` invocations from Django (`backend/apps/audit/server_ops.py`) and [setup_home_server.sh](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/deploy/home_server/setup_home_server.sh) (which now runs `rm -f /etc/sudoers.d/unicert-ops`). Both `unicert-web.service` and `unicert-worker.service` enforce `NoNewPrivileges=true`, `ProtectSystem=strict`, `ProtectHome=true`, `PrivateTmp=true`, `PrivateDevices=true`, `CapabilityBoundingSet=`, `RestrictSUIDSGID=true`, `LockPersonality=true`, `ProtectKernelModules=true`, `ProtectControlGroups=true`, and scoped `ReadWritePaths`/`ReadOnlyPaths`. Privileged `systemctl` and `smartctl` probes are isolated behind `/run/unicert-ops/control.sock` (`SocketMode=0660`, `SocketGroup=unicert`) serviced by [unicert_ops_helper.py](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/deploy/home_server/unicert_ops_helper.py) with `shell=False` command allowlists and independent `ALLOW_WEB_POWER_OPS` parsing from `/etc/unicert/unicert.env`. `AdminServerControlView.post` now mandates explicit recent reauthentication (`has_recent_reauth`) across ALL control actions plus typed `CONFIRM` on critical actions. | **Fixed Locally / Ready for controlled Toshiba staging verification** (must verify systemd socket & service restart behavior on live Toshiba Linux host). |
| **Cloudflare Quick Tunnel** (`unicert-quick-tunnel.service`) | Ephemeral `trycloudflare.com` tunnel pointing strictly to `http://127.0.0.1:8080`. Remains disabled (`ENABLE_QUICK_TUNNEL=false`) unless explicitly enabled by Admin. | No Cloudflare Zero-Trust gating on anonymous `trycloudflare.com`; app auth, MFA, lockouts, and Nginx rate limits bear public edge defense. |
| **NTP, Log Retention & Backups** (`chrony-certin.conf.example`, `logrotate-unicert`, `logrotate-unicert-nginx`, `setup_home_server.sh`) | **REMEDIATED (`VULN-PRV-02`):** Added NIC/NPL NTP template (`ntp.nic.in`, `time.nplindia.org`), extended app and Nginx logrotate retention to `rotate 180` daily archives, and set journald `MaxRetentionSec=180day` (`SystemMaxUse=400M`). Daily encrypted backup timer retains 14 days locally. | **Ready for controlled Toshiba staging verification** + requires optional off-host encrypted backup replication (`rclone`) before university production. |
| **Vite & CI Gates** (`frontend/vite.config.ts`, `.github/workflows/ci_deploy.yml`) | `sourcemap: false` (0 `.map` files in `dist/`), `esbuild.drop: ["debugger"]`, Service Worker bypasses `/api/*`, CI executes SHA-256 `requirements.lock` verification, `pip-audit`, `npm audit --omit=dev`, `pytest`, and `vite build`. | **Locally Verified.** |

---

## 3. Obsolete `deploy/` Root File Cleanup (`VULN-CFG-04` Resolved)

Legacy deployment scripts containing pre-hardening Nginx paths and stale headers were deleted from `deploy/`:
- Deleted `deploy/nginx_laptop_https.conf`
- Deleted `deploy/nginx_tls_waf.conf`
- Deleted `deploy/setup_laptop_ubuntu.sh`

Remaining supported templates were verified and documented:
- [deploy/cloudflared-config.yml.example](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/deploy/cloudflared-config.yml.example) updated to ingress `http://127.0.0.1:8080` instead of `ucert.example.edu`.
- [deploy/README.md](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/deploy/README.md) added as the canonical index of active `deploy/home_server/` and `deploy/systemd/` artifacts.
