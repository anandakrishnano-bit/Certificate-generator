# CMS Live Deployment Verification Report & Controlled Verification Plan

**Verification Date:** 2026-12-22  
**Primary Live Target URL:** `https://rrp-wooden-closes-britain.trycloudflare.com` (`/student`, `/faculty`, `/admin`)  
**Legacy Retired Trial URL Check:** `https://sis-kare-unicert-portal.onrender.com/api/health/` -> Connection timed out (retired in commit `fdd1161` on 2026-12-14)  
**Primary Live Verification Determination:** **PARTIAL READ-ONLY PASS (UNAUTHENTICATED SURFACE) / AUTHENTICATED WORKFLOWS `BLOCKED` — LIVE SERVER RUNS UNPATCHED COMMIT `de10470` BEHIND INTENDED HARDENED CODE**

> [!IMPORTANT]
> **Verification Priority Rule:** Local Windows SQLite checks (`63 passed`), local Vite builds, and local browser E2E runs are **supplementary development regression evidence only**. The live internet-accessible CMS deployment is NOT declared secure or verified end-to-end until the intended commit is deployed (with explicit approval) and every gate in Section 4 passes on the live public website using dedicated synthetic test accounts.
>
> **Accepted Design Decision:** Password-free Student login (`Register Number` + `Full Name` only, `VULN-AUTH-DESIGN-01`) is an intentional institutional design decision and must remain unchanged. Its residual impersonation risk is recorded as an **Accepted Design Risk**.

---

## 1. Live Deployment Identity & Infrastructure Comparison

Established from repository deployment records (`deploy/home_server/`, `git log`, conversation deployment logs) and strictly read-only HTTP/TLS/host checks performed on `2026-12-22`:

| Attribute | Live Deployed Website (`2026-12-22`) | Source-Code Intended for Deployment (Local Tree) |
| --- | --- | --- |
| **Public URL** | `https://rrp-wooden-closes-britain.trycloudflare.com` | Depends on operator activation (`trycloudflare.com` Quick Tunnel or future institutional domain) |
| **Public Edge / Hosting Provider** | **Cloudflare Quick Tunnel** (`Server: cloudflare`, `trycloudflare.com`, `cloudflared 2026.12.0` -> loopback `127.0.0.1:8080`, ephemeral URL, no SLA, no Cloudflare Access Zero-Trust gate) | Unchanged Quick Tunnel ingress (`deploy/home_server/nginx_lan.conf`), plus [deploy/cloudflared-config.yml.example](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/deploy/cloudflared-config.yml.example) fixed to `127.0.0.1:8080` |
| **Origin Server & OS** | Toshiba `home-server` (`Ubuntu 24.04.5 LTS`, `home-server`, LAN `192.168.220.14`, active `unicert-web`, `unicert-worker`, `postgresql`, `nginx`, `unicert-quick-tunnel`) | Same native Ubuntu stack, hardened with `NoNewPrivileges=true` + `unicert-ops.socket` helper & zero `sudoers` |
| **Deployed Application Commit** | **`de104705e1ec9139a175e1bf9c2497e45c2165f7`** (`de10470` / `origin/main`, 2026-12-21) | **61 modified files (`+1835/-1122` lines), 21 new files, 3 deleted files ahead of `de10470`** |
| **Live Frontend Bundle** | `/assets/index-_7hZqmmU.js` (`174,348` B) & `/assets/index-B6jH05Fd.css` (`sourcemap: false`) | Hardened build (`ReauthModal`, DPDP Privacy Notice footer, `autoComplete`/`trim` login fix, per-role custom column toggles) |
| **Database Engine** | **PostgreSQL `16.16`** (`Ubuntu 16.16-0ubuntu0.24.04.1`), 4 GB HDD tuning (`max_connections=30`, `shared_buffers=256MB`) | Same PostgreSQL 16 target + schema migration `masterdata/0005` (`PortalConfiguration` DPDP notice columns) |
| **Python Package Versions** | **`Django 5.1.15`**, **`djangorestframework 3.17.2`**, **`pymupdf 2.2`**, **`onnxruntime 1.32.0`** (unpinned; no lockfile deployed) | **`Django 5.2.20 LTS`**, **`djangorestframework 3.18.3`**, **`PyMuPDF 1.28.2`**, **0 `onnxruntime`**, 34-pkg SHA-256 [backend/requirements.lock](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/backend/requirements.lock) |
| **Nginx, Systemd & Logging** | Live `location /assets/` omits security headers; `/etc/systemd/system/unicert-web.service` lacks `NoNewPrivileges=true`; `/etc/sudoers.d/unicert-ops` present; `/etc/logrotate.d/unicert` `rotate 14`; `chrony` absent (`systemd-timesyncd` `Etc/UTC`) | Hardened `nginx_unicert_routes.snippet`, `unicert-ops.socket` without web `sudo`, `rotate 180` logs + `chrony-certin.conf.example` |
| **Live Env Context (`/api/portal/context/`)** | `environment_label: "STAGING-TESTING"`, `is_staging: true`, `portals.student: "https://student.ucert.local"` (`PORTAL_BASE_DOMAIN` default) | Adds optional `privacy_notice` payload when configured by Admin |

---

## 2. Live Read-Only Verification Checks Performed Today (`2026-12-22`)

Strictly non-destructive `GET` / `OPTIONS` / TLS / read-only host checks (zero `POST` requests, zero login attempts, zero DB writes, zero service restarts):

| Check Performed | Live Target & Method | Observed Live Result (`2026-12-22`) | Live Finding / Drift vs Hardened Source |
| --- | --- | --- | --- |
| **HTTP -> HTTPS Redirect** | `HEAD http://rrp-wooden-closes-britain.trycloudflare.com/student` | `301 Moved Permanently -> https://rrp-wooden-closes-britain.trycloudflare.com/student` (`Server: cloudflare`) | **PASS (Edge Redirect)** |
| **TLS Protocol & Certificate** | TLS handshake port `443` (`ssl.wrap_socket`) | `TLSv1.3` (`TLS_AES_256_GCM_SHA384`), Subject `CN=trycloudflare.com`, Issuer `Google Trust Services WE1`, Valid `Dec 3 2026` – `Mar 3 2027`, SANs `trycloudflare.com`, `*.trycloudflare.com` | **PASS (Edge TLS 1.3)** *(Cloudflare edge cert; terminates at Cloudflare, tunnels HTTP/2/QUIC to Nginx `127.0.0.1:8080`)* |
| **HTML & SPA Routes (`/student`, `/faculty`, `/admin`)** | HTTP `GET` + headless Chromium (`1280x800` & `390x844`) | `HTTP 200`, loads `/assets/index-_7hZqmmU.js`, `/assets/index-B6jH05Fd.css`, `/branding/*.png`; `0` console errors; `0` `.map` fetches; cross-portal footer scoped (`Student` -> `Faculty Portal` only); `STAGING-TESTING` notice banner shown; mobile `390x844` clean (`boundingBox` within `390.4px`) | **PASS (Unauthenticated UI)** *(Running `de10470` UI — lacks post-`de10470` Admin/DPDP Privacy Notice footer & `ReauthModal`)* |
| **Dynamic Response Headers** | `GET /student`, `/faculty`, `/admin`, `/api/*` | Present: `Strict-Transport-Security` (`31536000; includeSubDomains; preload`), `Content-Security-Policy` (`script-src 'self'`, `frame-ancestors 'none'`), `COOP: same-origin`, `Vary: Cookie, origin` | **MINOR CONFIG ISSUE:** Response emits duplicate headers (`X-Frame-Options: DENY,DENY`, `X-Content-Type-Options: nosniff,nosniff`, `Referrer-Policy` doubled, `Permissions-Policy` doubled, `X-Robots-Tag: none,none`) from Nginx + Django overlap |
| **Static Bundle Security Headers (`VULN-CFG-01`)** | `GET /assets/index-_7hZqmmU.js` | Returns `200`, ONLY `Cache-Control: max-age=2592000, public, immutable` & `Content-Type: application/javascript`. **Omitted:** `X-Frame-Options`, `X-Content-Type-Options`, `Referrer-Policy`, `Permissions-Policy` | **LIVE GAP CONFIRMED (`VULN-CFG-01`):** Fix in local [nginx_unicert_routes.snippet](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/deploy/home_server/nginx_unicert_routes.snippet) not yet deployed |
| **Source Maps & Sensitive Paths** | `GET /assets/index-_7hZqmmU.js.map`, `/.env`, `/.git/HEAD`, `/private_storage/` | All returned `HTTP 404` (`nginx`) with `X-Content-Type-Options`, `X-Frame-Options` | **PASS** |
| **Anonymous Health Endpoint (`VULN-SEC-11`)** | `GET /api/health/` | `200 OK`: `{"status":"ok","ready":true,"application":"ok","database":"ok","storage":"local_private_dir_ok","worker":"ok","queued_jobs":0,"disk_status":"ok","disk_free_mb":87051.1}` | **LIVE GAP CONFIRMED (`VULN-SEC-11`):** Unauthenticated callers can view `disk_free_mb`, `queued_jobs`, and storage driver status on `de10470` |
| **Unauthenticated Protected APIs & 404 Format** | `GET /api/auth/me/`, `/api/admin/server-ops/telemetry/`, `/api/admin/users/`, `/api/student/profile/`, `/api/nonexistent-test/` | Auth endpoints return `403` JSON (`"Authentication credentials were not provided."`, `correlation_id`); `404` returns clean JSON (`"Requested resource was not found."`), zero tracebacks/paths | **PASS (Unauthenticated Gates)** |
| **Proxy Spoof Header Check** | `GET /api/admin/server-ops/telemetry/` with `CF-Connecting-IP: 127.0.0.1` vs `X-Forwarded-For: 127.0.0.1` | Cloudflare Edge rejected client-supplied `CF-Connecting-IP` (`error code: 1000`, `403`); `X-Forwarded-For: 127.0.0.1` reached Django cleanly -> `403` not_authenticated | **PASS at Edge + Auth Gate** *(Local `REMOTE_ADDR in TRUSTED_PROXY_IPS` hardening in `de10470+` still pending deploy)* |
| **CORS Preflight (`VULN-CFG-02`)** | `OPTIONS /api/portal/context/` with untrusted `Origin` and same-origin `Origin` | Neither returned `Access-Control-Allow-Origin` (`Vary: origin`) | **DRIFT CONFIRMED:** Untrusted origin blocked, but `de10470` literal `"https://*.trycloudflare.com"` bug in `CORS_ALLOWED_ORIGINS` prevents regex matching; fixed via `CORS_ALLOWED_ORIGIN_REGEXES` locally |
| **Student Password-Free Auth UI** | DOM inspection on `/student` | Renders only `Register Number`, `Full Name`, `Sign In`, `Faculty Portal` link | **ACCEPTED DESIGN (`VULN-AUTH-DESIGN-01` Verified Live)** |
| **Authenticated Workflows (Student / Faculty / Admin)** | `Student` login/submit/upload/download, `Faculty` inspect/approve/generate, `Admin` workbook/template/user-recreate/backup/ops | **NOT RUN ON LIVE SITE** | **`BLOCKED`** (See Section 3) |

---

## 3. Honest Live Limitations & Why Authenticated Workflows Are `BLOCKED`

1. **No Synthetic Test Accounts or Synthetic Records Present on Live DB:** Following the `de10470` fresh-start reset on 2026-12-21, the live database holds only two administrator accounts (`9925009002`, `9925030002`), `0` Faculty users, `0` students, `0` workbooks, and `0` templates. Creating test users or synthetic records on the live database without explicit approval is prohibited (Requirements #8 and #9).
2. **Deployed Code Is Out of Date (`de10470`):** Even if synthetic accounts existed, running authenticated checks on `de10470` would test pre-remediation code lacking `VULN-AUTH-BUG-01` (added Faculty/Admin login fix), `VULN-CFG-01/03`, `VULN-DEP-01..04`, `VULN-SEC-01..15`, `VULN-CRY-02`, and `VULN-PRV-01..04`.
3. **Browser Sandbox Eval Constraints:** `page.evaluate`, cookies, and `localStorage`/`sessionStorage` APIs are restricted inside the headless browser sandbox; authenticated cookie flags (`HttpOnly`, `Secure`, `SameSite=Lax`) and `Cache-Control: no-store` on authenticated payloads must be inspected via `curl -i` / DevTools headers after controlled login in Phase 4 below.
4. **Ephemeral Tunnel Hostname:** `https://rrp-wooden-closes-britain.trycloudflare.com` is an unauthenticated temporary `trycloudflare.com` endpoint hosted from the Toshiba laptop (`home-server`), not final university domain hosting.

---

## 4. Controlled Live-Environment Verification Plan (Synthetic Data Only — Requires Explicit Operator Approval)

Do **not** execute Steps B–L below until the operator explicitly approves: (1) deploying the hardened commit to the target server, and (2) seeding/removing isolated synthetic test fixtures (`SYNTH_*`).

### Phase A: Pre-Deploy Snapshot & Controlled Update *(Operator Approval Required)*
1. Back up live PostgreSQL & encrypted files before changes: `sudo ucert-ctl backup` (verify `valid: true`, `db_mode: pg_dump`).
2. Deploy approved commit cleanly (`git pull`, `pip install --require-hashes -r backend/requirements.lock`, `npm ci && npm run build`, `migrate --noinput`, `collectstatic --noinput`), apply `unicert-ops.socket` / hardened systemd units / Nginx `/assets/` headers / 180-day `logrotate` / `chrony`, remove `/etc/sudoers.d/unicert-ops`, and record the exact newly deployed `git rev-parse HEAD` & live public URL (`ucert-ctl tunnel-url` or target production domain).

### Phase B: Synthetic Test Fixture Isolation Rules
- Create strictly synthetic accounts prefixed **`SYNTH_QA_`** (never real student names/roll numbers/workbooks):
  - Synthetic Admin (or dedicated temporary QA Admin rotated/removed post-test), `SYNTH_FAC_QA`, `SYNTH_FAC_OTHER_DEPT`, `SYNTH_STU_001` (`Register Number` + `Full Name` + dummy department `SYNTH-CS`, plus dummy `ADMIN_SECRET_NOTE` column to verify hidden column behavior live).
- Cleanly delete/purge all `SYNTH_*` records after verification and re-verify a clean state (or restore pre-test snapshot if requested).

### Phase C: Non-Destructive Live Execution Matrix

| Domain | Exact Controlled Live Check (Public HTTPS URL) | Pass Criteria |
| --- | --- | --- |
| **1. HTTPS & Edge Redirect** | `curl -sI http://<LIVE_HOST>/student`; TLS handshake check | HTTP -> `301 https://`; `TLSv1.2`/`TLSv1.3`; valid trusted CA cert |
| **2. Security Headers & Cache** | Inspect headers on `/student`, `/assets/index-*.js`, `/api/portal/context/`, and authenticated `/api/student/profile/` | `/assets/*.js` includes `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy`; `/api/*` enforces `Cache-Control: no-store, no-cache, must-revalidate, private` |
| **3. Authentication & Account Lifecycle** | Sign in as Admin (password + TOTP MFA + forced password rotation check if flagged); create `SYNTH_FAC_QA`, soft-delete it, **re-create `SYNTH_FAC_QA`**, sign in as recreated `SYNTH_FAC_QA`; test `SYNTH_STU_001` single-step login (`Register Number` + `Full Name` only — unchanged design); single wrong password check (max 1–2 probes, zero lockouts triggered) | Recreated `SYNTH_FAC_QA` logs in cleanly (`200`, zero tombstone bug `VULN-AUTH-BUG-01`); Student login works with Reg No + Name only (`200`); wrong creds return generic validation text cleanly without lockout disruption |
| **4. Session, Cookies & CSRF** | Inspect `Set-Cookie` headers on login & test a session-authenticated `POST` without `X-CSRFToken` | `sessionid` carries `HttpOnly; Secure; SameSite=Lax`; missing CSRF header returns `403`; password change / logout invalidates prior session cookie (`403` on replay) |
| **5. Role Permissions & Tenant Isolation** | `SYNTH_STU_001` calls `/api/admin/users/`, `/api/faculty/requests/`, `/api/admin/fields/`, and another synthetic student's request ID; `SYNTH_FAC_QA` calls an unpermitted department/event and `visible_to_faculty=False` custom column (`ADMIN_SECRET_NOTE`) | Cross-portal & cross-student calls return `403` / `404`; hidden admin columns & `expected_answer` rules stay redacted from Student and restricted Faculty |
| **6. API & CORS Behaviour** | `GET /api/health/` anonymous vs Admin; `OPTIONS` untrusted Origin vs live Origin; malformed JSON `POST` & non-existent UUID | Anonymous `/api/health/` reveals status only (no `disk_free_mb`/`queued_jobs`); untrusted `Origin` receives no `Access-Control-Allow-Origin`; malformed input returns sanitized `400` JSON + `correlation_id` |
| **7. File Upload Handling** | Upload synthetic `.xlsx` (with formula-prefixed cell `=1+1` and sensitive column); upload clean PDF template (`<=10MB`); `SYNTH_STU_001` uploads clean `%PDF-` attachment (`<=5MB`) + tries uploading spoofed `.txt` renamed `.pdf`; re-authenticate via masked `ReauthModal` for Admin export check | Spoofed mime/magic rejected cleanly (`400`); attachment saved encrypted at rest (`attachments/*.bin.enc`); Admin exported `.xlsx` neutralizes `=1+1` to `'=1+1`; `window.prompt()` never appears |
| **8. Certificate Generation & Downloads** | `SYNTH_FAC_QA` moves request `SUBMITTED -> UNDER_REVIEW -> APPROVED` and triggers PDF generation via `unicert-worker`; `SYNTH_STU_001` downloads PDF when permitted, and is blocked (`403`) when `student_download_allowed=False` or certificate revoked | Downloaded file starts with `%PDF-`, preserves template borders/seals, fits long synthetic student names without overflow; revoked cert download blocked cleanly |
| **9. Server Ops & Logging Boundaries** | Over public HTTPS URL, Admin checks App Services & tries `/api/admin/server-ops/telemetry/` + control action; inspect Nginx/Gunicorn/audit logs via `ucert-ctl` on host | Public tunnel blocks `/api/admin/server-ops/telemetry/` (`403`); logs preserve sanitized `X-Correlation-ID` with zero plaintext passwords, TOTP secrets, recovery codes, or raw student PII; `AuditLog` entries append properly |
| **10. Error Responses** | Trigger invalid routes, unauthenticated API calls, expired session probe | Zero stack traces, zero SQL/Python tracebacks, zero filesystem paths (`C:\`, `/var/lib/`, `/opt/`) exposed in HTTP responses or DOM |
| **11. Post-Test Cleanup** | Remove `SYNTH_*` test requests, templates, workbooks, and `SYNTH_*` student/faculty accounts using safe Admin lifecycle/purge, then run `/api/health/` & `ucert-ctl health` | Live environment restored cleanly to pre-test synthetic-free baseline (`ready: true`) |
