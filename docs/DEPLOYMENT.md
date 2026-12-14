# U-CERT Deployment Guide

## 1. Dedicated Linux Laptop Server (Ubuntu 24.04 LTS Server)

### Hardware Baseline
- **Minimum:** 2-core x86_64 CPU, 4 GB RAM (2 GB swap recommended), 20+ GB SSD, wired Ethernet preferred over Wi-Fi, working battery/UPS for brownout protection.
- **Resource Budgets (`deploy/systemd/`):** `unicert-web.service` (`MemoryMax=768M`, 2 Gunicorn workers x 4 threads), `unicert-worker.service` (`MemoryMax=512M`), PostgreSQL (~512M shared/work mem).

### Provisioning Steps
1. Clone repository to `/opt/unicert` and build frontend (`cd /opt/unicert/frontend && npm ci && npm run build`).
2. Run `sudo bash /opt/unicert/deploy/setup_laptop_ubuntu.sh`. This configures:
   - `systemd-logind` (`HandleLidSwitch=ignore`) so closing the laptop lid does not suspend the server.
   - `ufw` firewall allowing only ports `22`, `80`, and `443`.
   - `unicert-web.service`, `unicert-worker.service`, `unicert-backup.timer`, `unicert-healthcheck.timer`, and `/etc/logrotate.d/unicert`.
3. Configure `/etc/unicert/unicert.env` (`chmod 600`) with `DJANGO_SECRET_KEY`, `MASTER_KEY_ENCRYPTION_KEY_B64`, `DATABASE_URL`, `DJANGO_ALLOWED_HOSTS`, `PRIVATE_STORAGE_ROOT=/var/lib/unicert/private_storage`, `LOG_DIR=/var/log/unicert`, `WORKER_MODE=external`, and `DB_STATEMENT_TIMEOUT_MS=15000`.
4. Run migrations and static collection:
   ```bash
   cd /opt/unicert/backend
   DJANGO_SETTINGS_MODULE=config.settings.production /opt/unicert/.venv/bin/python manage.py migrate --noinput
   DJANGO_SETTINGS_MODULE=config.settings.production /opt/unicert/.venv/bin/python manage.py collectstatic --noinput
   DJANGO_SETTINGS_MODULE=config.settings.production /opt/unicert/.venv/bin/python manage.py bootstrap_admin
   ```
5. **Public HTTPS Access:**
   - **Direct Public IPv4/IPv6:** Configure DNS A/AAAA record, port-forward `80/443` on router to laptop, install `deploy/nginx_laptop_https.conf`, and obtain TLS certs with `certbot --nginx`.
   - **Behind ISP CGNAT:** Use `deploy/cloudflared-config.yml.example` (`cloudflared tunnel`) to expose HTTPS via Cloudflare Edge without opening inbound router ports.
6. Start services: `sudo systemctl start unicert-web unicert-worker unicert-backup.timer unicert-healthcheck.timer`.

## 2. Public Internet Access Readiness (Cloudflare Tunnel — CGNAT Safe)
- Do **not** expose router ports `80/443`, PostgreSQL `5432`, Gunicorn `8000`, or SSH `22` directly to the internet.
- When you have a domain on Cloudflare and explicitly approve going public, install `cloudflared` on `home-server` using `deploy/cloudflared-config.yml.example` (`systemd` service `cloudflared`).
- **Online vs Host Admin Ops Separation:** Authenticated online Admins (`IsAdminRole`) manage Master Data lifecycle, retention policies, application service status (`/api/admin/app-services/`), application metrics (`/api/admin/system-metrics/`), incidents, and failed background jobs over HTTPS from anywhere. Host OS hardware telemetry, SSH/sys logs, and reboot/poweroff (`IsPrivateLanAdmin` + `ALLOW_WEB_POWER_OPS=false`) remain strictly restricted to Private LAN and never exposed over public tunnels.

## 3. Master Data Retention CLI (`master_data_lifecycle`)
- Always run a dry-run preview first:
  ```bash
  DJANGO_SETTINGS_MODULE=config.settings.production /opt/unicert/.venv/bin/python /opt/unicert/backend/manage.py master_data_lifecycle --action archive --graduation-year 2021 --dry-run
  ```
- Execute archival (`--execute --confirm-count N --reason "..."`) or dependency-checked permanent deletion (`--action permanent_delete --execute --confirm-permanent PERMANENTLY_DELETE`). Source `MasterWorkbook` `.xlsx.enc` files are never automatically modified or deleted.

## 4. Obsolete Hosting Cleanup (Completed)
Removed unused PaaS/Docker/Neon files that were superseded by the dedicated Ubuntu Server native stack:
`render.yaml`, `Dockerfile`, `neon.ts`, `.neon`, root `package.json`/`package-lock.json`/`node_modules`, `docs/FREE_CLOUD_HOSTING_EVALUATION.md`, and the Render deploy job in `.github/workflows/ci_deploy.yml`.
