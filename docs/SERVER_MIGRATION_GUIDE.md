# U-CERT Portable Server Provisioning & Migration Guide

U-CERT contains zero hardcoded server hostnames, IP addresses, tunnel URLs, or database paths inside application source code (`backend/apps/`, `backend/config/`, `frontend/src/`). All environment-specific values live in `/etc/unicert/unicert.env` (or environment variables) and Nginx/systemd templates under `deploy/`.

---

## 1. Architecture Separation (Development vs. Staging vs. Production)

| Layer | Configuration Source | Notes |
|---|---|---|
| Application Code | `backend/`, `frontend/` | Portable Django 5 + Vite React build; no host/IP hardcoding |
| Runtime Environment | `/etc/unicert/unicert.env` (`chmod 640 root:unicert`) | Secrets, `DATABASE_URL`, `ALLOWED_HOSTS`, `ENVIRONMENT_LABEL` |
| Database | PostgreSQL (via `DATABASE_URL`) | Loopback or institutional TLS Postgres; separate DB user per app |
| Private Encrypted Storage | `PRIVATE_STORAGE_ROOT` or `S3_*` env vars | Encrypted `.bin` workbooks, templates, issued PDFs, attachments, backups |
| Web Proxy & TLS | Nginx (`deploy/home_server/` or site vhost) | Terminates HTTPS, applies security headers, proxies to `127.0.0.1:8000` |
| Background Worker | `unicert-worker.service` (`manage.py run_worker`) | Runs PDF generation, Excel imports, retryable storage cleanup |

---

## 2. Provisioning a Clean Target Linux Server (Ubuntu 24.04 LTS / Debian / RHEL-compatible)

1. **System Packages:** Python 3.12+, `python3-venv`, Node.js 20 LTS (for building frontend dist or copying built assets), PostgreSQL 16, Nginx, `ufw`, `fail2ban`, `logrotate`, fonts (`fonts-liberation`, `fonts-dejavu-core`).
2. **Create Dedicated Service User & Directories:**
   ```bash
   sudo useradd --system --home /nonexistent --shell /usr/sbin/nologin unicert
   sudo mkdir -p /opt/unicert /etc/unicert /var/lib/unicert/private_storage /var/log/unicert
   sudo chown root:unicert /etc/unicert && sudo chmod 750 /etc/unicert
   sudo chown -R unicert:unicert /var/lib/unicert /var/log/unicert && sudo chmod 750 /var/lib/unicert/private_storage
   ```
3. **Deploy Code & Build Assets:**
   ```bash
   git clone <repo-url> /opt/unicert
   cd /opt/unicert
   python3 -m venv .venv && .venv/bin/pip install -r backend/requirements.txt
   cd frontend && npm ci && npm run build
   ```
4. **Provision PostgreSQL Database:**
   - Create isolated database (e.g., `CREATE USER unicert WITH PASSWORD '...'; CREATE DATABASE unicert_prod OWNER unicert;`).
   - Do not expose PostgreSQL port `5432` in UFW.
5. **Configure Environment File (`/etc/unicert/unicert.env`):**
   - Start from `.env.example`. Set `ENVIRONMENT_LABEL=PRODUCTION` on final production hosts (`ENVIRONMENT_LABEL=STAGING / TESTING` on temporary test servers).
   - Generate unique keys (`DJANGO_SECRET_KEY`, `MASTER_KEY_ENCRYPTION_KEY_B64`), configure official domain hostnames, DB URL, SMTP, and storage path.
   - Secure permissions: `sudo chown root:unicert /etc/unicert/unicert.env && sudo chmod 640 /etc/unicert/unicert.env`.
6. **Initialize Schema & Static Assets:**
   ```bash
   cd /opt/unicert/backend
   sudo -u unicert bash -c 'set -a; source /etc/unicert/unicert.env; set +a; /opt/unicert/.venv/bin/python manage.py migrate --noinput && /opt/unicert/.venv/bin/python manage.py collectstatic --noinput'
   ```
7. **Install Systemd Units, Logrotate & Nginx VHost:**
   - Copy `deploy/systemd/unicert-web.service`, `unicert-worker.service`, `unicert-backup.*`, `unicert-healthcheck.*`.
   - Configure Nginx TLS for your domain (using ACME/Let's Encrypt or university CA cert) + include `/etc/nginx/snippets/unicert-app.conf`.
   - Enable services & timers (`systemctl enable --now unicert-web unicert-worker unicert-backup.timer unicert-healthcheck.timer nginx`).

---

## 3. Migrating Data from Toshiba Staging to Another Server (Optional — Only When Retaining State)

> **Important:** Do **not** migrate synthetic test records from Toshiba into final university production unless migrating curated templates/fields only; for final production, perform a clean fresh install and upload authorized templates and master Excel workbooks freshly. Review [PRODUCTION_CLEANUP_CHECKLIST.md](PRODUCTION_CLEANUP_CHECKLIST.md) first.

When moving U-CERT between servers (e.g., upgraded hardware):
1. **Verify Encrypted Backup Before Cutover (on Source Host):**
   ```bash
   sudo ucert-ctl backup
   sudo ls -lht /var/lib/unicert/private_storage/backups | head -n 5
   ```
   Or create an explicit SQL dump + storage archive:
   ```bash
   sudo -u postgres pg_dump --format=custom --file=/tmp/unicert_pre_cutover.dump unicert_test
   sudo tar --preserve-permissions -czf /tmp/unicert_storage.tar.gz -C /var/lib/unicert private_storage
   ```
2. **Transfer Over Encrypted SSH (`scp`/`rsync`):**
   Transfer the dump, storage archive, and (only if migrating existing encrypted blobs verbatim) the matching `MASTER_KEY_ENCRYPTION_KEY_B64` / `MASTER_KEYRING_JSON` securely over SSH. Never pass keys via unencrypted channels or Git.
3. **Restore on Target Server:**
   ```bash
   sudo -u postgres pg_restore --clean --if-exists --dbname=unicert_prod /tmp/unicert_pre_cutover.dump
   sudo tar --preserve-permissions -xzf /tmp/unicert_storage.tar.gz -C /var/lib/unicert/
   sudo chown -R unicert:unicert /var/lib/unicert/private_storage
   ```
   Verify `shasum`, remove temp files in `/tmp`, run `manage.py migrate --noinput`, and validate `/api/health/`, Audit Chain verify (`/api/admin/audit-logs/verify/`), and sample certificate download before switching DNS.
4. **DNS / TLS Switch & Verification:**
   Update DNS `A`/`AAAA` records to the new server IP, verify TLS cert validity (`curl -I https://<domain>/api/health/`), verify Admin/Faculty/Student logins, and stop services on the old server only after post-cutover verification succeeds.
5. **Rollback Procedure:**
   - Point DNS back to the previous server IP (keep TTL low ~60s ahead of cutover).
   - Or restore the pre-migration backup snapshot via `pg_restore --clean --if-exists` and restart `unicert-web` + `unicert-worker`.
