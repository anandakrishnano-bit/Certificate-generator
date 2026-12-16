# CMS Production Cutover & Staging Removal Checklist

Use this checklist before promoting CMS from the temporary Toshiba staging/testing host (`home-server`) to the university's final production server. **Do not copy staging data, staging keys, or temporary Quick Tunnel settings into university production.**

---

## 1. Remove / Disable Temporary Staging Infrastructure
- [ ] **Remove Cloudflare Quick Tunnel (`unicert-quick-tunnel.service`):**
  - On any machine decommissioned from staging: `sudo systemctl disable --now unicert-quick-tunnel` and remove `/etc/systemd/system/unicert-quick-tunnel.service`.
  - On the final production server, **do not install or enable Quick Tunnel** (`ENABLE_QUICK_TUNNEL=false` or omit entirely). Never permit `*.trycloudflare.com` in `DJANGO_ALLOWED_HOSTS`, `CORS_ALLOWED_ORIGINS`, or `CSRF_TRUSTED_ORIGINS`.
- [ ] **Remove `STAGING / TESTING` Environment Label:**
  - Set `ENVIRONMENT_LABEL=PRODUCTION` in `/etc/unicert/unicert.env`.
  - Verify `/api/portal/context/` returns `"is_staging": false` and the yellow `STAGING / TESTING` banner no longer appears on Login or Portal headers.
- [ ] **Disable Direct Web Host-Power Controls (`ALLOW_WEB_POWER_OPS`) & Home-Server Battery Monitor (`ENABLE_LAPTOP_POWER_MONITOR`):**
  - Set `ALLOW_WEB_POWER_OPS=false` (or omit) in `/etc/unicert/unicert.env` unless an isolated LAN appliance strictly requires web-triggered host power controls.
  - Confirm `ENABLE_LAPTOP_POWER_MONITOR` is `false` or `"auto"` alongside `ENVIRONMENT_LABEL=PRODUCTION` so the home-server laptop power/battery telemetry reader stays disabled in university production deployments (or remove `backend/apps/audit/home_server_power.py` telemetry wiring if not running on laptop hardware).
- [ ] **Restrict Admin Subnet if Institutional Policy Requires (`ADMIN_ALLOWED_CIDRS`):**
  - Optionally configure `ADMIN_ALLOWED_CIDRS` in `/etc/unicert/unicert.env` if `/api/admin/*` must be limited to campus/VPN IP ranges rather than open campus Wi-Fi or public internet.
- [ ] **Remove Bootstrap Credentials After Initial Admin Setup:**
  - Confirm `INITIAL_ADMIN_USERNAME` and `INITIAL_ADMIN_PASSWORD` are removed from `/etc/unicert/unicert.env` immediately after the first Administrator changes their password and enrolls TOTP MFA.

## 2. Clean Synthetic Test Data & Reset Test State
- [ ] **Wipe Synthetic Test Records (or Start with a Fresh Production Database):**
  - Recommended: Provision a clean PostgreSQL database on the production host (`migrate --noinput` + `bootstrap_admin`), rather than importing synthetic staging records.
  - Ensure zero synthetic `StudentMasterRecord`, synthetic `MasterWorkbook`, synthetic `CertificateRequest`, synthetic `IssuedCertificate`, or test faculty/admin accounts from Toshiba exist in production.
- [ ] **Clean Synthetic Storage Artifacts:**
  - Confirm `/var/lib/unicert/private_storage/` (`templates/`, `workbooks/`, `issued/`, `attachments/`, `backups/`) on the production server contains no staging files.
- [ ] **Clean Non-Institutional Development Artifacts:**
  - Verify `.env.local` (if used during local development) is **not** present on the production server and never committed to Git.

## 3. Rotate All Cryptographic Keys, Secrets & Accounts
- [ ] Generate brand-new `DJANGO_SECRET_KEY` (`openssl rand -base64 48`).
- [ ] Generate brand-new `MASTER_KEY_ENCRYPTION_KEY_B64` / `MASTER_KEYRING_JSON` (`openssl rand -base64 32`) — never reuse Toshiba's staging encryption keys in production.
- [ ] Use strong unique PostgreSQL role credentials (loopback TCP/Unix socket with TLS if DB is on a separate managed host).
- [ ] Enroll fresh TOTP MFA secrets & recovery codes for every production Administrator and Staff/Faculty account.

## 4. Replace Temporary Certificates & Hostnames with Official University Infrastructure
- [ ] **Official University Domain & Subdomains:**
  - Configure `PORTAL_BASE_DOMAIN` (e.g., `cert.university.edu`), `STUDENT_PORTAL_HOST`, `FACULTY_PORTAL_HOST`, and `ADMIN_PORTAL_HOST` in `/etc/unicert/unicert.env`.
  - Update `DJANGO_ALLOWED_HOSTS`, `CORS_ALLOWED_ORIGINS`, `CSRF_TRUSTED_ORIGINS` to official HTTPS origins only.
- [ ] **Valid Institutional TLS Certificate:**
  - Replace the self-signed `/etc/ssl/unicert/home-server.crt` LAN cert with an official institutional CA or Let's Encrypt TLS certificate (`nginx` server blocks with valid DNS names).
- [ ] **Official Mail (SMTP) & Optional Remote Object Storage (S3/R2):**
  - Configure institutional `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_USE_TLS`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `DEFAULT_FROM_EMAIL` for student email OTP verification and notifications.
  - If required by campus DR policy, configure `S3_BUCKET_NAME`, `S3_ENDPOINT_URL`, `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY`, and off-host encrypted backup replication.
- [ ] **Final Pre-Launch Gate Check:**
  - Re-run `python manage.py check --deploy` with production env, verify `DEBUG=False`, confirm `HTTP -> HTTPS` redirect, run full `pytest`, verify encrypted backup + restore test on the new host.
