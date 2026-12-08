# Deployment, Backup & Recovery Procedures

## 1. Production Configuration
1. Copy `.env.example` to `.env` and set strong random values for `DJANGO_SECRET_KEY` and `MASTER_KEY_ENCRYPTION_KEY_B64` (32-byte URL-safe base64 key).
2. Provision PostgreSQL and set `DATABASE_URL`.
3. Set `PRIVATE_STORAGE_ROOT` to a non-public, access-restricted directory (never inside `staticfiles/` or web server docroot).
4. Run migrations and build frontend assets:
   ```bash
   python backend/manage.py migrate --settings=config.settings.production
   python backend/manage.py collectstatic --noinput --settings=config.settings.production
   cd frontend && npm run build
   ```
5. Serve behind Nginx/Caddy with TLS 1.2/1.3 (`HTTPS`) and Gunicorn/Uvicorn.

## 2. Backup & Recovery
- **Before any major Excel master update or upgrade:**
  1. Dump PostgreSQL database (`pg_dump -Fc unicert_db > unicert_db.dump`) and encrypt with AES-256/GPG.
  2. Back up `PRIVATE_STORAGE_ROOT` (`workbooks/*.cdwb.enc`, `templates/*.pdf`, `issued/*.pdf.enc`, `attachments/*.bin`).
  3. Store `MASTER_KEY_ENCRYPTION_KEY_B64` in an institutional secret manager separately from database/file backups.
- **Restore:** Restore PostgreSQL dump, restore `PRIVATE_STORAGE_ROOT`, restore `MASTER_KEY_ENCRYPTION_KEY_B64` in environment, and verify login + sample certificate download.
