# U-CERT Operations & Maintenance Runbook

## Service Management (Linux Laptop)
- **Check status:** `systemctl status unicert-web unicert-worker postgresql nginx`
- **View logs:** `journalctl -u unicert-web -u unicert-worker -n 100 --no-pager` and `/var/log/unicert/unicert.log`
- **Health check:** `curl -s https://your-domain/api/health/` (verifies `application`, `database`, `storage`, `worker`, `disk_status`, `disk_free_mb`)
- **Admin metrics:** `GET /api/admin/system-metrics/` (requires Admin session)

## Automated Backups & Disaster Recovery
- **Daily Schedule:** `unicert-backup.timer` runs `manage.py backup_portal --retain-days 14` at `02:30` daily.
- **Off-host Storage:** Configure `rclone` in `unicert-backup.service` (`ExecStartPost`) so encrypted `.ucbak` archives are copied off the laptop. Secrets (`unicert.env`, KEK) should be backed up separately in an encrypted password manager.
- **Restore Procedure:**
  ```bash
  DJANGO_SETTINGS_MODULE=config.settings.production /opt/unicert/.venv/bin/python \
    /opt/unicert/backend/manage.py restore_portal /path/to/unicert_backup_YYYYMMDD_HHMMSS.ucbak \
    --target-storage-root /var/lib/unicert/private_storage --restore-db
  ```

## Failure Recovery Scenarios
- **Power Failure / Reboot:** `systemd` automatically starts `postgresql`, `unicert-web`, `unicert-worker`, and `nginx`. `unicert-worker` automatically recovers stale `PROCESSING` jobs past `timeout_seconds` into `RETRYING` or `FAILED`.
- **Worker Crash:** `Restart=always` (`RestartSec=5`) restarts `unicert-worker`; in-progress jobs recover via heartbeat timeout without duplicate certificate issuance.
- **Disk Exhaustion:** `unicert-healthcheck.timer` warns at `>= 85%` disk usage; `/api/health/` flags `disk_status: "warning" | "critical"`. Prune old `.ucbak` files or expand storage.
- **Network / ISP Interruption:** Local database and encrypted files remain intact; once connectivity returns, Nginx/Quick Tunnel resumes serving requests (note that `trycloudflare.com` URLs change after reconnect).

## Quick Tunnel Maintenance (Optional Testing)
- Start / show URL: `sudo ucert-ctl tunnel-start && ucert-ctl tunnel-url`
- Stop immediately when done: `sudo ucert-ctl tunnel-stop`
- See [docs/CLOUDFLARE_QUICK_TUNNEL.md](CLOUDFLARE_QUICK_TUNNEL.md) and [docs/TROUBLESHOOTING.md](TROUBLESHOOTING.md).
