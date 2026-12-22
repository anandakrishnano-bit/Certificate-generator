# CMS Deployment Guide — Ubuntu Server 24.04 LTS (Testing Environment)

## 1. Hardware Target & Cost Constraints
- **Target Host:** Toshiba laptop running **Ubuntu Server 24.04 LTS (x86-64)**, 2-core / 4-thread CPU, **4 GB RAM**, **500 GB HDD**.
- **Scope:** Six-month institutional testing environment using **synthetic test data only** (never production student records or live master Excel workbooks).
- **Budget:** ₹0 (free open-source software + optional free ephemeral Cloudflare Quick Tunnel; zero domain purchases, zero paid subscriptions, zero cloud hosting).
- **Independence:** Runs autonomously on the Toshiba 24/7; your Lenovo development PC connects over SSH/Git solely for code edits.

---

## 2. Architecture Choice: Native Ubuntu Services vs. Docker

| Criteria (on 4 GB RAM + HDD) | Native Ubuntu (`Nginx` + `Gunicorn` + `Worker` + `PostgreSQL`) | Docker / Compose Containers |
|---|---|---|
| **Idle RAM overhead** | **~0 MB** supervisor overhead | ~250–450 MB (`dockerd`, `containerd`, bridge networking) |
| **Disk / HDD I/O overhead** | Direct ext4 writes (`postgresql_4gb.conf` tuned for HDD) | Extra overlay2 filesystem layer & duplicate base images (1–3 GB) |
| **Debugging & Logs** | Native `journalctl` & `/var/log/unicert/` + built-in `ServerOpsPanel` telemetry | Requires `docker logs` wrappers and socket mounts for SMART/systemd telemetry |
| **Startup After Reboot** | Native `systemd` targets & timers (`unicert-web`, `unicert-worker`, `backup`, `healthcheck`) | Requires Docker daemon startup ordering |
| **Migration / Portability** | All code is standard Django 5 + PostgreSQL + Vite static bundle (`deploy/`) | Portable via container image, unnecessary for single-laptop host |

**Decision:** **Native Ubuntu Services** (`systemd` + `Nginx` + `Gunicorn` + `PostgreSQL`) is simpler, lighter on 4 GB RAM/HDD, natively integrated with `ServerOpsPanel` and `ucert-ctl`, and requires zero container runtime overhead.

### Resource Budgets Enforced (`deploy/`)
- `unicert-web.service` (Gunicorn WSGI): `MemoryMax=768M`, `CPUQuota=150%`, `2` workers × `4` threads (`127.0.0.1:8000`).
- `unicert-worker.service` (`manage.py run_worker`): `MemoryMax=512M`, `CPUQuota=100%`, polls DB every `1.5s`.
- PostgreSQL 16 (`deploy/home_server/postgresql_4gb.conf`): `max_connections=30`, `shared_buffers=256MB`, `effective_cache_size=1GB`, `work_mem=4MB`, `random_page_cost=4.0` (HDD-tuned).
- Swap: `2 GB` `/swapfile` (`vm.swappiness=10`) prevents OOM kills under peak PDF generation spikes.
- `chrony` + `journald`: Pinned NIC/NPL NTP sync (`ntp.nic.in`, `time.nplindia.org`) and `180-day` compressed log retention (`400 MB` journald cap + 180-day logrotate).
- `systemd-logind`: `HandleLidSwitch=ignore` so closing the laptop lid keeps services running continuously on AC power.

---

## 3. Complete Step-by-Step Ubuntu Installation Guide

### Step 1: Prepare Ubuntu Server 24.04 LTS
1. Connect Ethernet (preferred) or configure stable Wi-Fi DHCP reservation on the router for the Toshiba.
2. Ensure SSH key authentication is enabled and update the OS packages:
   ```bash
   sudo apt-get update && sudo apt-get upgrade -y
   ```

### Step 2: Clone Repository & Build Frontend
```bash
sudo mkdir -p /opt/unicert
sudo chown -R "$USER":"$USER" /opt/unicert
git clone https://github.com/anandakrishnano-bit/Certificate-generator.git /opt/unicert
cd /opt/unicert/frontend
npm ci
npm run build
```

### Step 3: Run Native Server Provisioning (`setup_home_server.sh`)
Inspect `/opt/unicert/deploy/home_server/setup_home_server.sh`, then run:
```bash
cd /opt/unicert
sudo bash deploy/home_server/setup_home_server.sh
```
This script idempotently performs:
1. Installs `python3`, `python3-venv`, `postgresql`, `nginx`, `avahi-daemon` (`.local` mDNS), `ufw`, `fail2ban`, `unattended-upgrades`, `logrotate`, `smartmontools`, fonts (`fonts-liberation`, `fonts-dejavu-core`).
2. Creates a `2 GB` swapfile, pins `chrony` to `ntp.nic.in`/`time.nplindia.org`, and retains `systemd-journald` logs up to `180 days` (`400 MB` cap).
3. Ignores laptop lid-close sleep via `/etc/systemd/logind.conf.d/99-unicert-server.conf`.
4. Configures HDD-tuned PostgreSQL (`unicert_test` database and `unicert` role with random password).
5. Creates unprivileged service account `unicert`, `/var/lib/unicert/private_storage` (`chmod 750`), `/var/log/unicert`, and `/etc/unicert/unicert.env` (`chmod 640 root:unicert`).
6. Generates a self-signed LAN TLS certificate at `/etc/ssl/unicert/home-server.crt` (only used on LAN before any public tunnel).
7. Creates Python `.venv` using hash-verified `requirements.lock`, runs `migrate`, `collectstatic`, and `bootstrap_admin` once.
8. Installs `nginx_lan.conf` + `/etc/nginx/snippets/unicert-app.conf`, `unicert_503.html`, `180-day` logrotate configs, `ucert-ctl`, removes any legacy `/etc/sudoers.d/unicert-ops`, and installs systemd units/sockets/timers (`unicert-ops.socket`, `unicert-web` with `NoNewPrivileges=true`, `unicert-worker`, `unicert-backup.timer`, `unicert-healthcheck.timer`). Leaves `unicert-quick-tunnel.service` **disabled and stopped**.
9. Configures `ufw` allowing **only ports 22 (SSH), 80 (HTTP->HTTPS redirect), and 443 (LAN HTTPS)**.

### Step 4: Verify Secret Permissions & Initial Login
1. Confirm restrictive permissions:
   ```bash
   sudo chmod 640 /etc/unicert/unicert.env
   sudo chown root:unicert /etc/unicert/unicert.env
   ```
2. Retrieve your one-time bootstrap administrator password once from `/etc/unicert/unicert.env` (`INITIAL_ADMIN_PASSWORD`), sign in on `https://<server-lan-ip>/admin`, change your password + enable TOTP MFA immediately, and then **remove** `INITIAL_ADMIN_USERNAME` and `INITIAL_ADMIN_PASSWORD` lines from `/etc/unicert/unicert.env`.

### Step 5: Verify Local-Network Health Before Any Public Exposure
Follow [docs/LOCAL_NETWORK_TESTING.md](LOCAL_NETWORK_TESTING.md) first using **synthetic data only**. Keep `ENABLE_QUICK_TUNNEL=false` and `unicert-quick-tunnel.service` stopped until local testing succeeds and you explicitly decide to test over the internet.

---

## 4. Operational Guides & Reference Matrix
- **Firewall Ports & Systemd Services:** [docs/FIREWALL_AND_SERVICES.md](FIREWALL_AND_SERVICES.md)
- **Local-Network Testing Guide:** [docs/LOCAL_NETWORK_TESTING.md](LOCAL_NETWORK_TESTING.md)
- **Cloudflare Quick Tunnel Guide (Zero-Cost Temporary Public Testing):** [docs/CLOUDFLARE_QUICK_TUNNEL.md](CLOUDFLARE_QUICK_TUNNEL.md)
- **Backup & Recovery Guide:** [docs/DEPLOYMENT_AND_BACKUP.md](DEPLOYMENT_AND_BACKUP.md) & [docs/MAINTENANCE.md](MAINTENANCE.md)
- **Troubleshooting Guide:** [docs/TROUBLESHOOTING.md](TROUBLESHOOTING.md)
- **Master Data Lifecycle CLI (`manage.py master_data_lifecycle`):** [docs/DATABASE.md](DATABASE.md)
- **Portable Migration to Final University Server:** [docs/SERVER_MIGRATION_GUIDE.md](SERVER_MIGRATION_GUIDE.md)
- **Pre-Production Staging Removal Checklist:** [docs/PRODUCTION_CLEANUP_CHECKLIST.md](PRODUCTION_CLEANUP_CHECKLIST.md)
