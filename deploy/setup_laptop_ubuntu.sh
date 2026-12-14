#!/usr/bin/env bash
# Idempotent Ubuntu 24.04 LTS Server provisioning script for hosting U-CERT on a dedicated laptop.
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
  echo "Run as root: sudo bash deploy/setup_laptop_ubuntu.sh"
  exit 1
fi

APP_DIR="/opt/unicert"
DATA_DIR="/var/lib/unicert"
LOG_DIR="/var/log/unicert"
ENV_DIR="/etc/unicert"

echo "[1/7] Installing system packages..."
apt-get update -y
apt-get install -y --no-install-recommends \
  python3 python3-venv python3-pip postgresql postgresql-contrib \
  nginx ufw fail2ban unattended-upgrades logrotate curl ca-certificates \
  fonts-liberation fonts-dejavu-core

echo "[2/7] Configuring laptop power/lid behavior for headless 24/7 operation..."
mkdir -p /etc/systemd/logind.conf.d
cat >/etc/systemd/logind.conf.d/99-unicert-server.conf <<'EOF'
[Login]
HandleLidSwitch=ignore
HandleLidSwitchExternalPower=ignore
HandleLidSwitchDocked=ignore
EOF
systemctl restart systemd-logind || true

echo "[3/7] Creating system user and directories..."
id -u unicert >/dev/null 2>&1 || useradd --system --home "$APP_DIR" --shell /usr/sbin/nologin unicert
mkdir -p "$APP_DIR" "$DATA_DIR/private_storage" "$LOG_DIR" "$ENV_DIR"
chown -R unicert:unicert "$DATA_DIR" "$LOG_DIR"
chmod 750 "$DATA_DIR/private_storage" "$ENV_DIR"

echo "[4/7] Configuring UFW firewall (allow SSH/HTTP/HTTPS only)..."
ufw default deny incoming
ufw default allow outgoing
ufw allow 22/tcp
ufw allow 80/tcp
ufw allow 443/tcp
ufw --force enable

echo "[5/7] Installing systemd units and logrotate..."
cp "$APP_DIR"/deploy/systemd/*.service /etc/systemd/system/
cp "$APP_DIR"/deploy/systemd/*.timer /etc/systemd/system/
cp "$APP_DIR"/deploy/logrotate-unicert /etc/logrotate.d/unicert
systemctl daemon-reload
systemctl enable unicert-web.service unicert-worker.service unicert-backup.timer unicert-healthcheck.timer

echo "[6/7] Setting up Python virtualenv & migrations..."
python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install --upgrade pip
"$APP_DIR/.venv/bin/pip" install -r "$APP_DIR/backend/requirements.txt"

echo "[7/7] Setup complete!"
echo "Next:"
echo "  1. Create PostgreSQL DB & user, and populate $ENV_DIR/unicert.env (chmod 600)."
echo "  2. Run: cd $APP_DIR/backend && DJANGO_SETTINGS_MODULE=config.settings.production $APP_DIR/.venv/bin/python manage.py migrate --noinput"
echo "  3. Run: cd $APP_DIR/backend && DJANGO_SETTINGS_MODULE=config.settings.production $APP_DIR/.venv/bin/python manage.py collectstatic --noinput"
echo "  4. Configure Nginx (deploy/nginx_laptop_https.conf) or Cloudflared (deploy/cloudflared-config.yml.example)."
echo "  5. Start services: systemctl start unicert-web unicert-worker unicert-backup.timer unicert-healthcheck.timer"
