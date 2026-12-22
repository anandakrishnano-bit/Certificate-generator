#!/usr/bin/env bash
# Lightweight native setup for Dedicated Linux Server (Ubuntu 24.04.5 LTS, 4GB+ RAM)
# Private LAN / Tunnel-ready deployment (no public DB/SSH exposure, no Docker overhead).
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
  echo "Run with sudo: sudo bash $0"
  exit 1
fi

APP_DIR="/opt/unicert"
DATA_DIR="/var/lib/unicert"
LOG_DIR="/var/log/unicert"
ENV_DIR="/etc/unicert"
ENV_FILE="$ENV_DIR/unicert.env"
LAN_IP=$(hostname -I | awk '{print $1}')

echo "[1/9] Installing lightweight native packages (no Docker)..."
export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get install -y --no-install-recommends \
  python3 python3-venv python3-pip postgresql postgresql-contrib \
  nginx avahi-daemon ufw fail2ban unattended-upgrades logrotate chrony curl ca-certificates \
  openssl smartmontools fonts-liberation fonts-dejavu-core git

if ! command -v node >/dev/null 2>&1; then
  curl -fsSL https://deb.nodesource.com/setup_20.x | bash -
  apt-get install -y --no-install-recommends nodejs
fi

echo "[2/9] Optimizing memory (swap check) & 500GB HDD journald limits..."
if ! swapon --show | grep -q '/'; then
  if [[ ! -f /swapfile ]]; then
    fallocate -l 2G /swapfile
    chmod 600 /swapfile
    mkswap /swapfile
    swapon /swapfile
    grep -q '/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
  fi
fi
sysctl -w vm.swappiness=10 >/dev/null
grep -q 'vm.swappiness' /etc/sysctl.conf || echo 'vm.swappiness=10' >> /etc/sysctl.conf

# Increase UDP socket buffers for cloudflared QUIC tunnel and prevent Wi-Fi power-save drops
cat >/etc/sysctl.d/99-unicert-net.conf <<'EOF'
net.core.rmem_max = 7500000
net.core.wmem_max = 7500000
EOF
sysctl -p /etc/sysctl.d/99-unicert-net.conf >/dev/null || true

if [[ -d /sys/module/rtl8723ae ]]; then
  cat >/etc/modprobe.d/rtl8723ae.conf <<'EOF'
options rtl8723ae fwlps=0 swlps=0 ips=0 aspm=0 disable_watchdog=1
EOF
fi
if [[ -d /etc/NetworkManager/conf.d ]]; then
  cat >/etc/NetworkManager/conf.d/99-unicert-wifi-powersave.conf <<'EOF'
[connection]
wifi.powersave = 2
EOF
  systemctl reload NetworkManager 2>/dev/null || true
fi

mkdir -p /etc/systemd/journald.conf.d
cat >/etc/systemd/journald.conf.d/99-unicert.conf <<'EOF'
[Journal]
SystemMaxUse=400M
MaxRetentionSec=180day
EOF
systemctl restart systemd-journald || true

if [[ -d /etc/chrony/conf.d ]]; then
  cp "$APP_DIR/deploy/home_server/chrony-certin.conf.example" /etc/chrony/conf.d/99-certin-ntp.conf
  systemctl restart chrony || true
fi

echo "[3/9] Keeping laptop awake on AC power (ignore lid close)..."
mkdir -p /etc/systemd/logind.conf.d
cat >/etc/systemd/logind.conf.d/99-unicert-server.conf <<'EOF'
[Login]
HandleLidSwitch=ignore
HandleLidSwitchExternalPower=ignore
HandleLidSwitchDocked=ignore
IdleAction=ignore
EOF
systemctl restart systemd-logind || true

echo "[4/9] Configuring PostgreSQL (4 GB RAM tuned) & database..."
PG_MAIN_DIR=$(dirname /etc/postgresql/*/main/postgresql.conf | head -n 1)
mkdir -p "$PG_MAIN_DIR/conf.d"
cp "$APP_DIR/deploy/home_server/postgresql_4gb.conf" "$PG_MAIN_DIR/conf.d/99-unicert-4gb.conf"
systemctl restart postgresql
DB_PASS=$(openssl rand -hex 20)
if [[ ! -f "$ENV_FILE" ]]; then
  sudo -u postgres psql -tc "SELECT 1 FROM pg_roles WHERE rolname='unicert'" | grep -q 1 || \
    sudo -u postgres psql -c "CREATE USER unicert WITH PASSWORD '$DB_PASS';"
  sudo -u postgres psql -tc "SELECT 1 FROM pg_database WHERE datname='unicert_test'" | grep -q 1 || \
    sudo -u postgres psql -c "CREATE DATABASE unicert_test OWNER unicert;"
fi

echo "[5/9] Creating unicert user, directories, and protected env file..."
id -u unicert >/dev/null 2>&1 || useradd --system --home "$APP_DIR" --shell /usr/sbin/nologin unicert
mkdir -p "$DATA_DIR/private_storage" "$LOG_DIR" "$ENV_DIR" /etc/ssl/unicert "$APP_DIR/backend/staticfiles"
usermod -aG systemd-journal,adm unicert || true
chown -R unicert:unicert "$DATA_DIR" "$LOG_DIR" "$APP_DIR/backend/staticfiles"
chown root:unicert "$ENV_DIR"
chown -R "${SUDO_USER:-root}:unicert" "$APP_DIR"
chmod 750 "$DATA_DIR/private_storage" "$ENV_DIR"

if [[ ! -f "$ENV_FILE" ]]; then
  DJANGO_SEC=$(openssl rand -base64 48 | tr -d '\n')
  KEK_B64=$(openssl rand -base64 32 | tr -d '\n')
  INIT_ADM_PW="UcertAdmin!$(openssl rand -hex 4)"
  cat >"$ENV_FILE" <<EOF
DJANGO_SETTINGS_MODULE=config.settings.production
ENVIRONMENT_LABEL=STAGING-TESTING
DJANGO_SECRET_KEY=$DJANGO_SEC
MASTER_KEY_ENCRYPTION_KEY_B64=$KEK_B64
DATABASE_URL=postgresql://unicert:${DB_PASS}@127.0.0.1:5432/unicert_test?sslmode=disable
DB_SSLMODE=disable
DB_STATEMENT_TIMEOUT_MS=15000
DJANGO_ALLOWED_HOSTS=127.0.0.1,localhost,home-server,home-server.local,${LAN_IP}
CORS_ALLOWED_ORIGINS=https://home-server.local,https://${LAN_IP},http://home-server.local,http://${LAN_IP}
CSRF_TRUSTED_ORIGINS=https://home-server.local,https://${LAN_IP},http://home-server.local,http://${LAN_IP}
PRIVATE_STORAGE_ROOT=/var/lib/unicert/private_storage
LOG_DIR=/var/log/unicert
WORKER_MODE=external
ENABLE_QUICK_TUNNEL=false
# Host power ops remain disabled by default; set true on private home LAN only if explicitly desired
ALLOW_WEB_POWER_OPS=false
INITIAL_ADMIN_USERNAME=ADMIN001
INITIAL_ADMIN_PASSWORD=$INIT_ADM_PW
EOF
  chown root:unicert "$ENV_FILE"
  chmod 640 "$ENV_FILE"
fi

echo "[6/9] Generating self-signed LAN TLS certificate for home-server.local & ${LAN_IP}..."
if [[ ! -f /etc/ssl/unicert/home-server.crt ]]; then
  openssl req -x509 -nodes -days 825 -newkey rsa:2048 \
    -keyout /etc/ssl/unicert/home-server.key \
    -out /etc/ssl/unicert/home-server.crt \
    -subj "/CN=home-server.local" \
    -addext "subjectAltName=DNS:home-server.local,DNS:home-server,IP:${LAN_IP},IP:127.0.0.1"
  chmod 600 /etc/ssl/unicert/home-server.key
fi

echo "[7/9] Building frontend, installing Python deps, and running migrations..."
python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install --upgrade pip -q
"$APP_DIR/.venv/bin/pip" install --require-hashes -r "$APP_DIR/backend/requirements.lock" -q
(cd "$APP_DIR/frontend" && npm ci --silent && npm run build)

set -a; source "$ENV_FILE"; set +a
(cd "$APP_DIR/backend" && \
  sudo -u unicert -E "$APP_DIR/.venv/bin/python" manage.py migrate --noinput && \
  sudo -u unicert -E "$APP_DIR/.venv/bin/python" manage.py collectstatic --noinput && \
  sudo -u unicert -E "$APP_DIR/.venv/bin/python" manage.py bootstrap_admin)

# Ensure web process has zero sudo privileges; use systemd socket helper (unicert-ops.socket)
rm -f /etc/sudoers.d/unicert-ops

echo "[8/9] Installing systemd units, Nginx LAN config, logrotate, and ucert-ctl..."
cp "$APP_DIR"/deploy/systemd/*.service /etc/systemd/system/
cp "$APP_DIR"/deploy/systemd/*.socket /etc/systemd/system/
cp "$APP_DIR"/deploy/systemd/*.timer /etc/systemd/system/
cp "$APP_DIR/deploy/logrotate-unicert" /etc/logrotate.d/unicert
cp "$APP_DIR/deploy/home_server/logrotate-unicert-nginx" /etc/logrotate.d/unicert-nginx
cp "$APP_DIR/deploy/home_server/ucert-ctl.sh" /usr/local/bin/ucert-ctl
chmod +x /usr/local/bin/ucert-ctl
chmod 750 "$APP_DIR/deploy/home_server/unicert_ops_helper.py" || true

mkdir -p /etc/nginx/snippets
cp "$APP_DIR/deploy/home_server/unicert_503.html" /etc/nginx/unicert_503.html
cp "$APP_DIR/deploy/home_server/nginx_unicert_routes.snippet" /etc/nginx/snippets/unicert-app.conf
cp "$APP_DIR/deploy/home_server/nginx_lan.conf" /etc/nginx/sites-available/unicert.conf
rm -f /etc/nginx/sites-enabled/default
ln -sf /etc/nginx/sites-available/unicert.conf /etc/nginx/sites-enabled/unicert.conf
nginx -t

systemctl daemon-reload
systemctl enable avahi-daemon fail2ban unicert-ops.socket unicert-web unicert-worker unicert-backup.timer unicert-healthcheck.timer
systemctl restart avahi-daemon fail2ban nginx unicert-ops.socket unicert-web unicert-worker
systemctl start unicert-backup.timer unicert-healthcheck.timer

echo "[9/9] Hardening SSH & UFW firewall (LAN HTTP/HTTPS/SSH only)..."
cat >/etc/ssh/sshd_config.d/99-unicert-hardening.conf <<'EOF'
PermitRootLogin no
MaxAuthTries 4
X11Forwarding no
EOF
systemctl reload ssh || systemctl reload sshd || true

ufw default deny incoming
ufw default allow outgoing
ufw allow 22/tcp
ufw allow 80/tcp
ufw allow 443/tcp
ufw --force enable

echo "============================================================"
echo "U-CERT Home Server Ready (Private LAN Testing)"
echo "URL (mDNS): https://home-server.local/"
echo "URL (IP):   https://${LAN_IP}/"
echo "Health:     ucert-ctl health"
echo "Tunnel:     Disabled & stopped by default (see docs/CLOUDFLARE_QUICK_TUNNEL.md)"
echo "============================================================"
