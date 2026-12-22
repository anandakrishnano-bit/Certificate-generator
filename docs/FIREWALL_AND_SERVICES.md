# Firewall Ports, Bind Addresses & Services Reference

## 1. Network Ports & Exposure Boundaries

| Port | Protocol | Bind Address | Process | UFW Inbound Rule | Reachability | Purpose |
|---|---|---|---|---|---|---|
| `22` | TCP | `0.0.0.0` (SSH) | `sshd` | `ALLOW` (LAN recommended) | Local Network / Admin | SSH maintenance (key auth, root login disabled, Fail2ban protected) |
| `80` | TCP | `0.0.0.0` | `nginx` | `ALLOW` | Local Network | Redirects plain HTTP requests (`301`) to HTTPS `443` |
| `443` | TCP | `0.0.0.0` | `nginx` | `ALLOW` | Local Network | Primary TLS reverse proxy (enforces security headers, 15 MB body limit, rate limits, static asset cache) |
| `8080` | TCP | `127.0.0.1` | `nginx` | `DENY` (default deny) | **Loopback Only** | Dedicated Nginx origin for optional `cloudflared` Quick Tunnel (`http://127.0.0.1:8080`); preserves rate limits & headers without exposing port externally |
| `8000` | TCP | `127.0.0.1` | `gunicorn` (`unicert-web`) | `DENY` | **Loopback Only** | Django WSGI application upstream; never exposed to LAN or internet |
| `5432` | TCP | `127.0.0.1` | `postgresql` | `DENY` | **Loopback Only** | PostgreSQL database; never exposed over LAN or Quick Tunnel |
| `5353` | UDP | LAN | `avahi-daemon` | Local mDNS | Local Network | Optional mDNS resolution for `home-server.local` |

> **Important:** Verify firewall status anytime with `sudo ufw status numbered` and socket bindings with `ss -tulnp`. PostgreSQL (`5432`), Gunicorn (`8000`), and the Nginx tunnel origin (`8080`) must bind strictly to `127.0.0.1` (`localhost`).

---

## 2. Managed Systemd Services & Timers

| Unit Name | Enabled at Boot? | Running User | Memory Cap | Role |
|---|---|---|---|---|
| `nginx.service` | Yes (`enabled`) | `www-data` | Managed by OS | Reverse proxy, TLS termination, rate limiting, static `/assets/` delivery, custom 413/429/502/503 error responses |
| `postgresql.service` | Yes (`enabled`) | `postgres` | ~256–512 MB (`postgresql_4gb.conf`) | Persistent institutional & workflow database (`unicert_test`) |
| `unicert-web.service` | Yes (`enabled`) | `unicert` | `MemoryMax=768M` | Gunicorn WSGI (`2` workers × `4` threads, `--bind 127.0.0.1:8000`, `NoNewPrivileges=true`, `ProtectSystem=strict`, `ProtectHome=true`) |
| `unicert-worker.service` | Yes (`enabled`) | `unicert` | `MemoryMax=512M` | Persistent background worker running `manage.py run_worker --poll-interval 1.5` (`NoNewPrivileges=true`) |
| `unicert-ops.socket` / `unicert-ops.service` | Yes (`socket enabled`) | `root` (socket group `unicert`, `0660`) | `MemoryMax=64M` | On-demand allowlisted host-ops socket daemon (`/run/unicert-ops/control.sock`); eliminates `sudoers` from Gunicorn |
| `unicert-backup.timer` | Yes (`enabled`) | `unicert` (via oneshot) | Low (runs `02:30` daily) | Runs encrypted `manage.py backup_portal --retain-days 14` |
| `unicert-healthcheck.timer` | Yes (`enabled`) | Root / `curl` check | Minimal (every 5 min) | Probes `/api/health/` (`X-Forwarded-Proto: https`) and warns if disk exceeds `85%` |
| `unicert-quick-tunnel.service` | **No (`disabled`)** | `unicert` | `MemoryMax=128M` | Optional outbound `cloudflared` Quick Tunnel to `http://127.0.0.1:8080`. Starts **only** when explicitly invoked by the administrator after local verification. |
| `fail2ban.service` | Yes (`enabled`) | `root` | Low | Protects SSH against brute-force logins |
| `avahi-daemon.service` | Yes (`enabled`) | `avahi` | Minimal | Resolves `home-server.local` on LAN |
