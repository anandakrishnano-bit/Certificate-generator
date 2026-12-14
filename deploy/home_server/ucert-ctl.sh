#!/usr/bin/env bash
# Simple operational helper for U-CERT on home-server
set -euo pipefail

APP_DIR="/opt/unicert"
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
    sudo -u unicert bash -c "set -a; source /etc/unicert/unicert.env; set +a; DJANGO_SETTINGS_MODULE=config.settings.production $APP_DIR/.venv/bin/python $APP_DIR/backend/manage.py backup_portal --retain-days 14"
    ;;
  update)
    cd "$APP_DIR"
    sudo -u ananda git pull --ff-only
    "$APP_DIR/.venv/bin/pip" install -r "$APP_DIR/backend/requirements.txt"
    cd "$APP_DIR/frontend" && npm ci && npm run build
    cd "$APP_DIR/backend"
    sudo -u unicert bash -c "set -a; source /etc/unicert/unicert.env; set +a; DJANGO_SETTINGS_MODULE=config.settings.production $APP_DIR/.venv/bin/python manage.py migrate --noinput && DJANGO_SETTINGS_MODULE=config.settings.production $APP_DIR/.venv/bin/python manage.py collectstatic --noinput"
    sudo systemctl restart unicert-web unicert-worker
    sudo systemctl reload nginx
    echo "Update complete."
    ;;
  *)
    echo "Usage: ucert-ctl {status|health|logs|restart|backup|update}"
    exit 1
    ;;
esac
