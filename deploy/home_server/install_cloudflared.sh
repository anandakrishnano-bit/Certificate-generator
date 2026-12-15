#!/usr/bin/env bash
# Zero-cost installer for official Cloudflare `cloudflared` CLI (x86_64/amd64 Ubuntu).
# Installs the binary cleanly WITHOUT starting or enabling any public tunnel.
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
  echo "Run with sudo: sudo bash $0"
  exit 1
fi

ARCH=$(dpkg --print-architecture)
if [[ "$ARCH" != "amd64" && "$ARCH" != "arm64" ]]; then
  echo "Unsupported architecture '$ARCH' for automatic deb install."
  exit 1
fi

if command -v cloudflared >/dev/null 2>&1; then
  echo "cloudflared is already installed: $(cloudflared --version)"
  exit 0
fi

TMP_DEB=$(mktemp --suffix=.deb)
trap 'rm -f "$TMP_DEB"' EXIT

URL="https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-${ARCH}.deb"
echo "Downloading official cloudflared package ($ARCH) from Cloudflare GitHub releases..."
curl -fsSL "$URL" -o "$TMP_DEB"
dpkg -i "$TMP_DEB"
if [[ -x /usr/bin/cloudflared && ! -e /usr/local/bin/cloudflared ]]; then
  ln -s /usr/bin/cloudflared /usr/local/bin/cloudflared
fi

echo "============================================================"
echo "cloudflared installed: $(cloudflared --version)"
echo "Quick Tunnel service remains STOPPED and DISABLED by default."
echo "When explicitly approved for temporary public testing:"
echo "  1. Set ENABLE_QUICK_TUNNEL=true in /etc/unicert/unicert.env"
echo "  2. sudo systemctl restart unicert-web"
echo "  3. sudo ucert-ctl tunnel-start && ucert-ctl tunnel-url"
echo "Note: trycloudflare.com URLs are temporary and change after restart."
echo "============================================================"
