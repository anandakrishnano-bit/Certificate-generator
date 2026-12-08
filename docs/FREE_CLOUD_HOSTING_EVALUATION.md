# Free Cloud Hosting Evaluation & Deployment Guide

## 1. Recommended Free-Tier Architecture
Because free PaaS containers use **ephemeral local filesystems** (restarts or redeploys wipe local disk), UniCertPortal separates compute, database, and encrypted file storage across free-tier services:

1. **Web Compute (Django + Gunicorn + WhiteNoise React SPA):** **Render Free Web Service** (or **Koyeb Free** / **Fly.io**).
   - Provides automatic HTTPS/TLS, Git-based deployment, health checks (`/api/health/`), and environment variables.
   - **Limitation:** Render's Free tier spins down after **15 minutes of inactivity**, causing a ~30–50 second cold start on the next request. Do not use artificial ping traffic to bypass provider limits; upgrade to a paid tier if instant 24/7 response is required.
2. **Managed PostgreSQL:** **Neon Free Tier** or **Supabase Free PostgreSQL**.
   - Provides persistent PostgreSQL over TLS (`sslmode=require`), automated snapshots, and survives web container restarts/redeploys.
   - **Limitation:** Free PostgreSQL tiers cap storage (e.g. 0.5 GB on Neon) and compute hours/connections.
3. **Encrypted Private Object Storage:** **Cloudflare R2 Free Tier** (10 GB/month storage, zero egress fees) or **Backblaze B2 Free (10 GB)**.
   - Stores Master Excel workbooks, PDF templates, issued PDF certificates, attachments, and `.ucbak` backups outside the web container.
   - All sensitive files are encrypted with **AES-256-GCM** inside Django *before* upload to R2/S3, using `MASTER_KEY_ENCRYPTION_KEY_B64` stored only in the hosting provider's secret environment variables.

## 2. Steps to Go Live on Public HTTPS
1. Push `UniCertPortal/` to a private GitHub repository (never commit `.env` or keys).
2. Create a free PostgreSQL database on Neon/Supabase and a private bucket on Cloudflare R2.
3. Connect the GitHub repository on Render using `render.yaml` and set `DATABASE_URL`, `MASTER_KEY_ENCRYPTION_KEY_B64`, `DJANGO_ALLOWED_HOSTS`, `S3_*`, `CORS_ALLOWED_ORIGINS`, and `CSRF_TRUSTED_ORIGINS`.
4. Verify `GET https://<your-service>.onrender.com/api/health/` returns `{"status":"ok","database":"ok","storage":"remote_s3_ok"}`.
5. Run the remote acceptance checklist (Student, Faculty, and Admin login from separate devices, request submission, faculty approval, remote PDF generation, container restart persistence check, and backup verification).
