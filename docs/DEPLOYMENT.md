# U-CERT Deployment & Infrastructure Guide

For backup and disaster-recovery procedures, also see [DEPLOYMENT_AND_BACKUP.md](DEPLOYMENT_AND_BACKUP.md) and [FREE_CLOUD_HOSTING_EVALUATION.md](FREE_CLOUD_HOSTING_EVALUATION.md).

## 1. Current Deployment Architecture
- **Container Build (`Dockerfile`):** Multi-stage build — Stage 1 (`node:20-alpine`) runs `npm ci && npm run build` for `frontend/`; Stage 2 (`python:3.12-slim`) installs `backend/requirements.txt`, collects static files via WhiteNoise, runs `manage.py migrate --noinput`, and starts Gunicorn.
- **Render Blueprint (`render.yaml`):** Service `sis-kare-unicert-portal` (`https://sis-kare-unicert-portal.onrender.com`), health check `/api/health/`, connected to PostgreSQL (`DATABASE_URL`).
- **GitHub Actions (`.github/workflows/ci_deploy.yml`):** On push/PR to `main`, runs `pytest -v` and `npm ci && npm run build`; on push to `main`, optionally triggers `RENDER_DEPLOY_HOOK_URL`.
- **Multi-Host Nginx Reverse Proxy (`deploy/nginx_tls_waf.conf`):** Configures TLS 1.3/1.2 server blocks for `student.u-cert.yourdomain.com`, `faculty.u-cert.yourdomain.com`, and `admin.u-cert.yourdomain.com`.

## 2. Required Production Environment Variables
| Variable | Purpose |
|---|---|
| `DJANGO_SETTINGS_MODULE` | `config.settings.production` |
| `DJANGO_SECRET_KEY` | Strong random Django secret key |
| `MASTER_KEY_ENCRYPTION_KEY_B64` | 32-byte URL-safe base64 KEK for AES-256-GCM envelope encryption |
| `DATABASE_URL` | PostgreSQL connection URI (`sslmode=require`) |
| `PORTAL_BASE_DOMAIN` | Base domain (e.g. `u-cert.yourdomain.com`) |
| `DJANGO_ALLOWED_HOSTS` | Comma-separated allowed hostnames |
| `CORS_ALLOWED_ORIGINS` | Comma-separated `https://` origins |
| `CSRF_TRUSTED_ORIGINS` | Comma-separated `https://` origins |
| `S3_BUCKET_NAME`, `S3_ENDPOINT_URL`, `S3_REGION`, `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY` | Persistent private object storage (recommended for Render so PDF templates & issued certificates survive container restarts) |

## 3. Infrastructure Requiring External Setup (Not Automated)
1. **Custom Domain & DNS:** Purchase domain and create `CNAME`/`A` records for `student.u-cert.<domain>`, `faculty.u-cert.<domain>`, and `admin.u-cert.<domain>`.
2. **S3 / Cloudflare R2 Bucket:** Provision a private bucket and set `S3_*` variables so `/api/health/` reports `"storage": "s3_ok"` instead of `"local_private_dir_ok"`.
3. **SMTP Email Relay:** Configure `EMAIL_HOST` / SMTP settings for production student OTP and faculty reset notifications.
4. **Local Connector Service:** On the administrator's workstation, run `python -m local_connector.server --excel <path> --device-id <id> --secret <secret> --cert <cert.pem> --key <key.pem>`.
