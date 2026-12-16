# CMS — Certificate Management System

CMS (Certificate Management System) is a centralized, production-hardened institutional certificate management platform for student certificate applications, faculty verification against official records, administrator approval and issuance authority, master-data lifecycle governance, and template-exact PDF generation.

- **Repository:** https://github.com/anandakrishnano-bit/Certificate-generator

---

## 1. Key Capabilities
- **Master Data as Single Source of Truth:** All student identity and academic attributes (`registration_number`, `full_name`, `department`, `email`, `batch_label`, `graduation_year`, custom Excel fields) derive strictly from AES-256-GCM encrypted `MasterWorkbook` imports / `StudentMasterRecord` rows — zero hardcoded student or institution fixtures.
- **Master Data Retention & Lifecycle Governance:** Admin UI (`MasterLifecyclePanel`) and server CLI (`manage.py master_data_lifecycle`) support searching/filtering by Graduation Batch, Graduation Year, Department, and Register Numbers; mandatory dry-run impact previews; dependency checks (blocking deletion when pending requests, issued certificates, or active retention windows exist); reversible cohort archival; re-auth-gated permanent deletion; and preservation of original Excel workbooks.
- **Separate Student, Faculty & Administrator Portals:** Host-only sessions, middleware cross-portal isolation, real-time non-reloading tab sync (`/api/events/pulse/`), responsive mobile/desktop layout (`320px+`), scannable KPI dashboards, and alternating grey/white tables.
- **Side-by-Side Record Verification Viewer:** Compares student submissions against official Master Data (and optional HMAC-secured `local_connector/`) with formatting normalization and mismatch flagging.
- **Configurable Approval & Issuance Authority:** Faculty-then-admin or direct admin workflows, optimistic `version` locking, duplicate-generation guards (`409 Conflict`), controlled reissue, and certificate revocation.
- **Template-Exact PDF Generation:** `PyMuPDF`, `fontTools`, `ReportLab`, and `pikepdf` preserve borders, seals, signatures, and styling while measuring exact font metrics to auto-scale dynamic fields without overflow or overlap, backed by a live Original-vs-Generated PNG preview.
- **Persistent Background Processing & Recovery:** Database-backed `BackgroundJob` queue executed by `manage.py run_worker` (`unicert-worker.service`), complete with worker heartbeats, retries, cancellation, incident logging (`SystemIncident`), encrypted `.ucbak` backups (`backup_portal` / `restore_portal`), and remote online app-service monitoring (`AdminAppServiceStatusView`).

---

## 2. Portal Overview
- **Student Portal (`/student` or `student.<domain>`):** Password-free Register Number + Full Name verification against active Master Data; dynamic conditional certificate forms; document attachments; live request tracking; verified PDF download.
- **Faculty Portal (`/faculty` or `faculty.<domain>`):** KPI overview dashboard, permission-scoped request queues, 7-section Record Verification Viewer, mismatch flagging, batch verification, and authorized PDF generation.
- **Administrator Portal (`/admin` or `admin.<domain>`):** KPI dashboard, full approval/revocation/reissue authority, faculty RBAC & password-reset management, encrypted Master Workbook import & dynamic field registry, **Data Retention & Deletion** & **Portal Configuration**, PDF template editor/preview, tamper-evident hash-chained audit logs, and Server Operations telemetry/logs.

---

## 3. Architecture & Technology Stack
- **Backend:** Python 3.12, Django 5.1, Django REST Framework, PostgreSQL (`psycopg` v3), `argon2-cffi`, `cryptography`, `pyotp`, `openpyxl`, `msoffcrypto-tool`, `PyMuPDF`, `pikepdf`, `reportlab`, `fonttools`, `gunicorn`, `whitenoise`.
- **Frontend:** React 18, TypeScript, Vite 5, Bootstrap 5 (`CmsLoader`, `PortalShell`, `DataTable`, `MasterLifecyclePanel`, `ServerOpsPanel`, `CampusVisual`).
- **Hosting Stack (`deploy/`):** Native Ubuntu 24.04 LTS Server (`systemd` `unicert-web` + `unicert-worker` + Nginx TLS reverse proxy + PostgreSQL + automated backup/health timers + optional outbound `cloudflared` tunnel).

---

## 4. Quick Development Setup
See [docs/DEVELOPMENT_SETUP.md](docs/DEVELOPMENT_SETUP.md) for detailed Windows PowerShell and Linux setup commands.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
cd backend
..\.venv\Scripts\python.exe manage.py migrate
..\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
```
In a second terminal:
```powershell
cd frontend
npm install
npm run dev -- --port 5173
```

---

## 5. Verification
- **Backend Tests (`backend/`):** `..\.venv\Scripts\python.exe -m pytest -v` (`28 passed`).
- **Frontend Build (`frontend/`):** `npx tsc --noEmit && npm run build`.

---

## 6. Documentation Index
- [Maintainers Guide](MAINTAINERS_GUIDE.md)
- [System Architecture](docs/ARCHITECTURE.md)
- [Database Design](docs/DATABASE.md)
- [REST API Reference](docs/API.md)
- [Security Architecture](docs/SECURITY.md) & [Threat Model](docs/THREAT_MODEL_AND_SECURITY.md)
- [Certificate Workflow](docs/CERTIFICATE_WORKFLOW.md)
- [Local Development Setup](docs/DEVELOPMENT_SETUP.md)
- [Testing & Verification](docs/TESTING.md)
- [Deployment Guide (Ubuntu 24.04)](docs/DEPLOYMENT.md) & [Firewall Ports & Services](docs/FIREWALL_AND_SERVICES.md)
- [Local-Network Testing Guide](docs/LOCAL_NETWORK_TESTING.md) & [Cloudflare Quick Tunnel Guide](docs/CLOUDFLARE_QUICK_TUNNEL.md)
- [Backup & Disaster Recovery](docs/DEPLOYMENT_AND_BACKUP.md) & [Troubleshooting Guide](docs/TROUBLESHOOTING.md)
- [Operations & Maintenance Runbook](docs/MAINTENANCE.md)
- [Quality Audit](docs/QUALITY_AUDIT.md)
- [Changelog](CHANGELOG.md) | [Security Policy](SECURITY.md) | [Contributing](CONTRIBUTING.md)
