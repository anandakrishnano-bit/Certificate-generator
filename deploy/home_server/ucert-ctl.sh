#!/usr/bin/env bash
# Operational helper for U-CERT on dedicated Ubuntu Server (status, health, backups, updates, Quick Tunnel).
set -euo pipefail

APP_DIR="/opt/unicert"
ENV_FILE="/etc/unicert/unicert.env"
CMD="${1:-status}"

case "$CMD" in
  status)
    systemctl status unicert-web unicert-worker postgresql nginx --no-pager -l
    ;;
  health)
    curl -sk https://127.0.0.1/api/health/ | python3 -m json.tool
    echo "--- Disk Usage ---"
    df -h / /var/lib/unicert
    echo "--- Memory ---"
    free -h
    ;;
  logs)
    journalctl -u unicert-web -u unicert-worker -n 80 --no-pager
    ;;
  restart)
    sudo systemctl restart unicert-web unicert-worker
    sudo systemctl reload nginx
    echo "Services restarted."
    ;;
  backup)
    sudo -u unicert bash -c "set -a; source $ENV_FILE; set +a; DJANGO_SETTINGS_MODULE=config.settings.production $APP_DIR/.venv/bin/python $APP_DIR/backend/manage.py backup_portal --retain-days 14"
    ;;
  update)
    APP_OWNER=$(stat -c '%U' "$APP_DIR")
    cd "$APP_DIR"
    sudo -u "$APP_OWNER" git pull --ff-only
    "$APP_DIR/.venv/bin/pip" install --require-hashes -r "$APP_DIR/backend/requirements.lock" -q
    cd "$APP_DIR/frontend" && npm ci && npm run build
    cd "$APP_DIR/backend"
    sudo -u unicert bash -c "set -a; source $ENV_FILE; set +a; DJANGO_SETTINGS_MODULE=config.settings.production $APP_DIR/.venv/bin/python manage.py migrate --noinput && DJANGO_SETTINGS_MODULE=config.settings.production $APP_DIR/.venv/bin/python manage.py collectstatic --noinput"
    sudo systemctl restart unicert-web unicert-worker
    sudo systemctl reload nginx
    echo "Update complete."
    ;;
  tunnel-start)
    if ! command -v cloudflared >/dev/null 2>&1; then
      echo "cloudflared is not installed. Run: sudo bash $APP_DIR/deploy/home_server/install_cloudflared.sh" >&2
      exit 1
    fi
    sudo systemctl start unicert-quick-tunnel
    for _ in $(seq 1 15); do
      if "$0" tunnel-url >/dev/null 2>&1; then
        break
      fi
      sleep 1
    done
    "$0" tunnel-url || true
    ;;
  tunnel-stop)
    sudo systemctl stop unicert-quick-tunnel
    echo "Quick Tunnel stopped; public trycloudflare.com endpoint closed."
    ;;
  tunnel-restart)
    sudo systemctl restart unicert-quick-tunnel
    for _ in $(seq 1 15); do
      if "$0" tunnel-url >/dev/null 2>&1; then
        break
      fi
      sleep 1
    done
    "$0" tunnel-url || true
    ;;
  tunnel-status)
    systemctl status unicert-quick-tunnel --no-pager -l || true
    ;;
  tunnel-url)
    if ! systemctl is-active --quiet unicert-quick-tunnel; then
      echo "Quick Tunnel service is not running. Start it with: sudo ucert-ctl tunnel-start" >&2
      exit 1
    fi
    INV_ID=$(systemctl show -p InvocationID --value unicert-quick-tunnel 2>/dev/null || true)
    if [[ -n "$INV_ID" ]]; then
      URL=$(journalctl _SYSTEMD_INVOCATION_ID="$INV_ID" --no-pager 2>/dev/null | grep -oE 'https://[a-zA-Z0-9-]+\.trycloudflare\.com' | tail -n 1 || true)
    else
      URL=$(journalctl -u unicert-quick-tunnel -n 120 --no-pager 2>/dev/null | grep -oE 'https://[a-zA-Z0-9-]+\.trycloudflare\.com' | tail -n 1 || true)
    fi
    if [[ -n "$URL" ]]; then
      echo "Active Temporary Quick Tunnel URL: $URL"
      echo "  Student Portal: $URL/student"
      echo "  Faculty Portal: $URL/faculty"
      echo "  Admin Portal:   $URL/admin"
      echo "WARNING: Ephemeral trycloudflare.com URLs are temporary and will change after restart or reconnection."
    else
      echo "No active trycloudflare.com URL found for current tunnel session yet. Retry shortly or check: systemctl status unicert-quick-tunnel" >&2
      exit 1
    fi
    ;;
  *)
    echo "Usage: ucert-ctl {status|health|logs|restart|backup|update|tunnel-start|tunnel-stop|tunnel-restart|tunnel-status|tunnel-url}"
    exit 1
    ;;
esac
