# PostgreSQL & Toshiba Ubuntu Server Staging Verification Runbook

**Status:** Prepared locally (`2026-12-22`) — **DO NOT EXECUTE ON TOSHIBA WITHOUT EXPLICIT USER APPROVAL.**  
**Purpose:** Verify all features tested locally on Windows/SQLite against real **PostgreSQL 16**, **Ubuntu 24.04 systemd**, **Nginx**, and the confined **`unicert-ops.socket`** daemon on Toshiba LAN (`192.168.220.22` / `home-server.local`) *before* any public exposure.

---

## 1. Pre-Deploy Backup & Clean Rollback Baseline

Before pulling approved commits onto Toshiba:
1. Create a fresh pre-upgrade encrypted backup on Toshiba:
   ```bash
   sudo ucert-ctl tunnel-stop || true
   sudo ucert-ctl backup
   sudo ls -lh /var/lib/unicert/private_storage/backups/ | head -n 5
   ```
2. Record current Git commit on `/opt/unicert` for instant rollback (`git rev-parse HEAD`).
3. Verify secret permissions stay restricted (`chmod 640 /etc/unicert/unicert.env`, owner `root:unicert`).

---

## 2. Controlled Deployment & Privilege-Isolation Cutover

After explicit approval to deploy:
1. Pull commit and install **hash-verified** backend dependencies + rebuild frontend:
   ```bash
   cd /opt/unicert && sudo -u ananda git pull --ff-only
   sudo /opt/unicert/.venv/bin/pip install --require-hashes -r /opt/unicert/backend/requirements.lock
   cd /opt/unicert/frontend && npm ci && npm run build
   ```
2. Update systemd units/sockets, remove legacy sudoers, install 180-day logrotate & NIC/NPL chrony configs:
   ```bash
   sudo rm -f /etc/sudoers.d/unicert-ops
   sudo cp /opt/unicert/deploy/systemd/*.service /etc/systemd/system/
   sudo cp /opt/unicert/deploy/systemd/*.socket /etc/systemd/system/
   sudo cp /opt/unicert/deploy/systemd/*.timer /etc/systemd/system/
   sudo chmod 750 /opt/unicert/deploy/home_server/unicert_ops_helper.py
   sudo cp /opt/unicert/deploy/logrotate-unicert /etc/logrotate.d/unicert
   sudo cp /opt/unicert/deploy/home_server/logrotate-unicert-nginx /etc/logrotate.d/unicert-nginx
   sudo cp /opt/unicert/deploy/home_server/nginx_unicert_routes.snippet /etc/nginx/snippets/unicert-app.conf
   sudo cp /opt/unicert/deploy/home_server/chrony-certin.conf.example /etc/chrony/conf.d/99-certin-ntp.conf
   sudo systemctl daemon-reload
   sudo systemctl enable --now unicert-ops.socket
   sudo nginx -t && sudo systemctl reload nginx
   ```
3. Run PostgreSQL migrations & static asset collection:
   ```bash
   cd /opt/unicert/backend
   sudo -u unicert bash -c 'set -a; . /etc/unicert/unicert.env; set +a; DJANGO_SETTINGS_MODULE=config.settings.production /opt/unicert/.venv/bin/python manage.py migrate --noinput && /opt/unicert/.venv/bin/python manage.py collectstatic --noinput'
   sudo -u unicert bash -c 'set -a; . /etc/unicert/unicert.env; set +a; DJANGO_SETTINGS_MODULE=config.settings.production /opt/unicert/.venv/bin/python manage.py migrate_legacy_attachments --dry-run'
   sudo systemctl restart unicert-web unicert-worker
   ```

---

## 3. PostgreSQL, Systemd, Nginx & Security Verification Checklist

Run every check below on Toshiba and record pass/fail outputs:

1. **PostgreSQL Migrations, Locking & JSON/Index Verification:**
   ```bash
   cd /opt/unicert/backend
   sudo -u unicert bash -c 'set -a; . /etc/unicert/unicert.env; set +a; DJANGO_SETTINGS_MODULE=config.settings.production /opt/unicert/.venv/bin/python manage.py check --deploy'
   sudo -u unicert bash -c 'set -a; . /etc/unicert/unicert.env; set +a; DJANGO_SETTINGS_MODULE=config.settings.production /opt/unicert/.venv/bin/python manage.py showmigrations --list'
   ```
   - Verify `select_for_update()` row locking & JSON indexes in PostgreSQL using synthetic data (`django-db` read/write concurrency smoke check or `psql -d unicert_test -c "\di"` confirming `(status, submitted_at)`, `(student_id, status)`, `(graduation_year, department)` indexes).
   - Verify PostgreSQL is bound strictly to loopback (`ss -tulnp | grep 5432` -> `127.0.0.1:5432` only; never `0.0.0.0`).
2. **Encrypted Backup & Scratch Restore Consistency Verification:**
   ```bash
   sudo ucert-ctl backup
   LATEST=$(ls -t /var/lib/unicert/private_storage/backups/*.ucbak | head -n 1)
   sudo -u unicert bash -c "set -a; . /etc/unicert/unicert.env; set +a; DJANGO_SETTINGS_MODULE=config.settings.production /opt/unicert/.venv/bin/python /opt/unicert/backend/manage.py restore_portal \"$LATEST\" --target-storage-root /tmp/cms_restore_verify"
   ls -la /tmp/cms_restore_verify
   sudo rm -rf /tmp/cms_restore_verify
   ```
   - Verify `manifest.json` SHA-256 verification passed and PostgreSQL dump (`database.pgdump`) is present inside the encrypted `.ucbak` archive.
3. **Web Service Privilege Isolation & Helper Verification:**
   ```bash
   systemctl show -p NoNewPrivileges,ProtectSystem,ProtectHome,PrivateDevices unicert-web.service
   sudo test ! -f /etc/sudoers.d/unicert-ops && echo "SUDOERS_REMOVED_OK"
   systemctl status unicert-ops.socket unicert-web unicert-worker postgresql nginx --no-pager
   ```
   - Confirm `unicert-web.service` reports `NoNewPrivileges=yes`, `ProtectSystem=strict`, `ProtectHome=yes`, `PrivateDevices=yes`.
   - From LAN Admin Server Ops UI, verify hardware telemetry (`CPU`, `RAM`, `battery`, `smartctl`) returns real values and service reload triggers via `unicert-ops.socket` cleanly without `sudo`.
4. **Nginx Headers, Anonymous Health Redaction & Static Assets Check:**
   ```bash
   curl -skI https://127.0.0.1/assets/$(basename /opt/unicert/frontend/dist/assets/*.js | head -n1)
   curl -sk https://127.0.0.1/api/health/
   ```
   - Confirm `/assets/*.js` emits `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy`.
   - Confirm anonymous `/api/health/` omits `disk_free_mb`, `queued_jobs`, and internal paths.
5. **CERT-In Time Sync & 180-Day Log Retention Check:**
   ```bash
   chronyc tracking
   grep -E "MaxRetentionSec|rotate" /etc/systemd/journald.conf.d/99-unicert.conf /etc/logrotate.d/unicert /etc/logrotate.d/unicert-nginx
   ```
6. **UFW & Quick Tunnel Isolation Check:**
   ```bash
   sudo ufw status numbered
   systemctl is-enabled unicert-quick-tunnel || true
   systemctl is-active unicert-quick-tunnel || true
   ```
   - Confirm only `22/tcp`, `80/tcp`, `443/tcp` open; `unicert-quick-tunnel` stays `disabled` and `inactive` until approved.

---

## 4. Rollback Procedure
If any verification step fails on Toshiba:
```bash
sudo systemctl stop unicert-web unicert-worker
cd /opt/unicert && sudo -u ananda git reset --hard <PREVIOUS_COMMIT_HASH>
sudo -u unicert bash -c 'set -a; . /etc/unicert/unicert.env; set +a; DJANGO_SETTINGS_MODULE=config.settings.production /opt/unicert/.venv/bin/python /opt/unicert/backend/manage.py restore_portal <PRE_DEPLOY_BACKUP.ucbak> --target-storage-root /var/lib/unicert/private_storage --restore-db'
sudo systemctl start unicert-web unicert-worker
```
