# CMS Deployment Directory Index

## Active Toshiba Home-Server Configuration (`deploy/home_server/` & `deploy/systemd/`)
- [home_server/setup_home_server.sh](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/deploy/home_server/setup_home_server.sh): Main idempotent Ubuntu Server 24.04 provisioning script (swap, journald 180-day cap, chrony NIC/NPL NTP, PostgreSQL 16 tuning, `requirements.lock` hash-verified pip install, `unicert` user, self-signed LAN TLS, Nginx, systemd units/sockets/timers, SSH hardening, UFW).
- [home_server/nginx_lan.conf](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/deploy/home_server/nginx_lan.conf): Active Nginx server blocks (`80 -> 443` LAN HTTPS + loopback `127.0.0.1:8080` Quick Tunnel origin).
- [home_server/nginx_unicert_routes.snippet](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/deploy/home_server/nginx_unicert_routes.snippet): Active route rules, timeouts, rate-limit zones, dotfile blocks, and `/assets/` security headers.
- [home_server/unicert_ops_helper.py](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/deploy/home_server/unicert_ops_helper.py): Isolated UNIX-socket root helper activated on demand by `unicert-ops.socket` (eliminates `/etc/sudoers.d/unicert-ops` and allows `NoNewPrivileges=true` on Gunicorn).
- [home_server/ucert-ctl.sh](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/deploy/home_server/ucert-ctl.sh): Server CLI for status, health, logs, backups, updates, and explicit Quick Tunnel start/stop/URL lookup.
- [home_server/postgresql_4gb.conf](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/deploy/home_server/postgresql_4gb.conf): 4 GB RAM / 500 GB HDD PostgreSQL 16 configuration.
- [home_server/install_cloudflared.sh](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/deploy/home_server/install_cloudflared.sh): Zero-cost installer for `cloudflared` (tunnel stays stopped/disabled by default).
- [home_server/unicert_503.html](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/deploy/home_server/unicert_503.html): Custom Nginx offline fallback page.
- [home_server/logrotate-unicert-nginx](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/deploy/home_server/logrotate-unicert-nginx) & [logrotate-unicert](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/deploy/logrotate-unicert): Daily 180-day compressed log retention rules.
- `systemd/`: `unicert-web.service`, `unicert-worker.service`, `unicert-ops.socket`, `unicert-ops.service`, `unicert-backup.*`, `unicert-healthcheck.*`, `unicert-quick-tunnel.service`.

## Reference Examples Only (Not Auto-Installed)
- [cloudflared-config.yml.example](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/deploy/cloudflared-config.yml.example): Reference for future named Cloudflare Tunnels routed via `127.0.0.1:8080`.
- [wg0.conf.example](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/deploy/wg0.conf.example): WireGuard Admin VPN isolation template.
- [home_server/nginx_app_vhost.conf.example](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/deploy/home_server/nginx_app_vhost.conf.example): Reusable isolated Nginx vhost template for hosting extra apps on Toshiba.
- [home_server/chrony-certin.conf.example](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/deploy/home_server/chrony-certin.conf.example): Reference NTP config (`ntp.nic.in`, `time.nplindia.org`) installed by `setup_home_server.sh`.
