# CMS System Architecture

## Overview
CMS (**Certificate Management System**) is a centralized client-server institutional certificate management platform built with **React + TypeScript + Bootstrap 5** on the frontend and **Django 5 + Django REST Framework** on the backend, backed by **PostgreSQL** and **AES-256-GCM private encrypted object storage**.

## Request & Execution Flow
```text
Browser Client (Student / Faculty / Admin)
   │ HTTPS (TLS 1.2/1.3)
   ▼
Nginx Reverse Proxy (or Cloudflare Tunnel Edge)
   ├─ Static /assets/* served directly (immutable cache)
   ├─ Rate limiting (/api/auth/: 10r/m, /api/: 120r/m), max body 15 MB
   └─ Proxy pass -> 127.0.0.1:8000 (X-Forwarded-Proto, trusted proxy IP)
         ▼
Gunicorn WSGI Runtime (2 workers, 4 threads, MemoryMax 768M)
   ├─ CorrelationAndMetricsMiddleware (X-Correlation-ID, latency, slow SQL)
   ├─ SecurityHeadersAndSessionMiddleware (host-based portal isolation, CIDR guard)
   ├─ DRF Views + unicert_exception_handler (sanitized JSON + correlation_id)
   ├─ PostgreSQL (short atomic transactions, select_for_update, statement_timeout)
   ├─ PrivateObjectStorage (AES-256-GCM envelope encryption, local private dir or R2/S3)
   └─ BackgroundJob table ──▶ manage.py run_worker (systemd unicert-worker.service)
```

## Component Boundaries
1. **Client Interface (`frontend/src/`):** Renders portal UIs (`LoginPage`, `StudentPortal`, `FacultyPortal`, `AdminPortal`), polls background jobs, and never makes authoritative approval or PDF generation decisions.
2. **Reverse Proxy (`deploy/home_server/nginx_lan.conf` & `nginx_unicert_routes.snippet`):** Terminates TLS on LAN and proxies loopback Quick Tunnel traffic on `127.0.0.1:8080`, applies security headers (including `/assets/`), rate limits auth/API traffic, and serves built static assets.
3. **Authentication & Authorization (`apps/accounts/`):** Argon2id hashing, host-only sessions, TOTP MFA + single-use backup codes, recent re-authentication, and server-side RBAC (`faculty_has_perm`).
4. **Master Data Integration (`apps/masterdata/`):** Encrypted workbook storage, in-memory `openpyxl` parsing, dynamic `CertificateField` discovery, duplicate-row protection, Master-Data-Only student truth (`StudentMasterRecord`), cohort retention/archival (`lifecycle_service.py`), `PortalConfiguration`, and restricted export.
5. **Workflow & Document Engine (`apps/certificates/`):** State-machine transitions with optimistic `version` locking, PyMuPDF + pikepdf + fontTools metric-based PDF fitting, and `BackgroundJob` queue (`run_worker`).
6. **Observability & Recovery (`apps/audit/`):** Hash-chained `AuditLog` + JSONL mirror, `/api/health/` readiness check, `/api/admin/system-metrics/`, and encrypted `.ucbak` backup/restore commands.
