# U-CERT — University Certificate Management System

U-CERT is a role-isolated university certificate management system for student certificate applications, faculty verification against official records, administrator approval and issuance authority, and genuine PDF certificate generation.

- **Repository:** https://github.com/anandakrishnano-bit/Certificate-generator
- **Live Render Deployment:** https://sis-kare-unicert-portal.onrender.com (`/student`, `/faculty`, `/admin`)

---

## 1. Purpose & Key Features
U-CERT replaces manual spreadsheet-and-email certificate workflows with a structured, auditable three-portal platform while protecting the administrator's master Excel database:

- **Separate Student, Faculty & Administrator Portals** with host-only cookies, middleware role isolation, and code-split frontend bundles.
- **Side-by-Side Record Verification Viewer** comparing student answers against official database records with formatting normalization and mismatch flagging.
- **Master Excel Privacy & Local Data Connector** (`local_connector/`) keeping the master `.xlsx`/`.xlsm` on the administrator's computer behind HMAC-SHA256 + nonce + TLS authentication and local SQLite indexing.
- **Configurable Approval & Issuance Authority** supporting faculty-then-admin approval, direct admin approval, per-certificate-type generation permissions, duplicate-generation blocking (`409`), controlled reissue, and revocation.
- **Template-Exact PDF Generation** using PyMuPDF, ReportLab, fontTools, and pikepdf with dynamic font fitting and live PNG previews.
- **Tamper-Evident Security** with Argon2id passwords, TOTP MFA + backup codes, admin-approved faculty password resets, password-free student login (OTP / activation code), AES-256-GCM envelope encryption, and SHA-256 hash-chained audit logs.

---

## 2. Portal Capabilities

### Student Portal (`/student` or `https://student.u-cert.<domain>`)
- Password-free login via Register Number + Full Name + 6-digit verification/activation code.
- Dynamic certificate application forms with conditional questions and draft auto-save.
- PDF/PNG/JPG supporting document uploads and resubmission for additional-info requests.
- Real-time status tracking and PDF download (enabled only after issuance and blocked if revoked).

### Faculty Portal (`/faculty` or `https://faculty.u-cert.<domain>`)
- Dashboard counts and paginated incoming request queue filtered by assigned certificate types/departments.
- 7-section **Record Verification Viewer** (side-by-side comparison, missing info, attachments, approval history).
- Actions: Approve, Reject, Request Additional Information, Save Pending Remarks, Flag Database Mismatch, and authorized Individual/Batch Record Verification (500+ students).

### Administrator Portal (`/admin` or `https://admin.u-cert.<domain>`)
- **Certificate Approvals:** Review all requests, inspect verification reports & faculty remarks, approve/reject/return to faculty, batch generate, revoke, or perform controlled reissue.
- **Account & Security Management:** Create/edit/activate/suspend/soft-delete/restore accounts, revoke sessions, approve/reject faculty password-reset requests, issue student activation codes, and configure granular `FacultyPermission`s.
- **Master Excel & Local Connector:** Configure `LocalConnectorConfig`, register/revoke `ConnectorDevice`s, review flagged mismatches, or import encrypted workbooks with dynamic custom-field discovery.
- **Templates, Types & Audit:** Upload/re-upload/delete PDF templates, map placeholders with live preview, configure per-type workflow rules, and verify the SHA-256 audit log chain.

---

## 3. Architecture & Technology Stack
- **Backend:** Python 3.12, Django 5.1, Django REST Framework, `argon2-cffi`, `cryptography`, `pyotp`, `openpyxl`, `msoffcrypto-tool`, `PyMuPDF`, `pikepdf`, `reportlab`, `fonttools`, `psycopg`, `boto3`, `gunicorn`, `whitenoise`.
- **Frontend:** React 18, TypeScript, Vite 5, Bootstrap 5.
- **Local Connector:** Python standard library (`http.server`, `ssl`, `sqlite3`, `hmac`) + `openpyxl`, `msoffcrypto-tool`.
- **Deployment:** Docker multi-stage build (`Dockerfile`), Render (`render.yaml`), GitHub Actions (`.github/workflows/ci_deploy.yml`), Nginx (`deploy/nginx_tls_waf.conf`).

### Directory Structure
```text
UniCertPortal/
├── backend/                # Django 5 + DRF API, models, migrations, PDF/Excel engines, pytest suite
├── frontend/               # React + TypeScript + Vite code-split portals & PWA assets
├── local_connector/        # Administrator-local SQLite indexer & HMAC-authenticated connector server
├── deploy/                 # Nginx 3-host TLS 1.3 + WAF configuration & WireGuard example
├── docs/                   # Architecture, Database, API, Security, Deployment, Testing & Setup docs
├── .github/                # CI/CD workflow, issue templates, PR template
├── MAINTAINERS_GUIDE.md    # Comprehensive technical handbook for maintainers
├── CHANGELOG.md            # Versioned change history
├── CONTRIBUTING.md         # Contribution guidelines
├── SECURITY.md             # Security policy & vulnerability reporting
└── CODE_OF_CONDUCT.md      # Community standards
```

---

## 4. Quick Local Development Setup
For full Windows PowerShell and Linux/macOS instructions, see [docs/DEVELOPMENT_SETUP.md](docs/DEVELOPMENT_SETUP.md).

1. **Prerequisites:** Python 3.12+, Node.js 20+, Git.
2. **Install Backend & Run Migrations:**
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt
   cd backend
   ..\.venv\Scripts\python.exe manage.py migrate
   ..\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000
   ```
3. **Install & Start Frontend (new terminal):**
   ```powershell
   cd frontend
   npm install
   npm run dev -- --port 5173
   ```
4. **Access Portals Locally:**
   - Student: `http://localhost:5173/student`
   - Faculty: `http://localhost:5173/faculty`
   - Administrator: `http://localhost:5173/admin`
5. **Environment Variables:** Copy `.env.example` to `.env` for production/staging configuration. Never commit `.env` or keys.

---

## 5. Testing & Production Build
- **Backend Tests (`backend/`):**
  ```powershell
  ..\.venv\Scripts\python.exe -m pytest -v
  ```
- **Frontend Production Build (`frontend/`):**
  ```powershell
  npm run build
  ```

---

## 6. Deployment, Security & Privacy Overview
- **Deployment:** Configured for Docker + Render (`render.yaml`) and Nginx 3-subdomain TLS (`deploy/nginx_tls_waf.conf`). See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).
- **Security:** Host-only cookies, middleware portal-role isolation, Argon2id + TOTP MFA, AES-256-GCM encrypted storage, and SHA-256 audit hash chaining. See [docs/SECURITY.md](docs/SECURITY.md).
- **Data Privacy:** Master Excel workbooks remain private (encrypted or on the admin workstation via `local_connector/`) and are never exposed to student/faculty browsers.

---

## 7. Documentation & Repository Links
### Project Documentation
- [Maintainers Guide](MAINTAINERS_GUIDE.md)
- [System Architecture](docs/ARCHITECTURE.md)
- [Database Schema & ER Diagram](docs/DATABASE.md)
- [REST API Reference](docs/API.md)
- [Security Architecture](docs/SECURITY.md) & [Threat Model](docs/THREAT_MODEL_AND_SECURITY.md)
- [Certificate Workflow](docs/CERTIFICATE_WORKFLOW.md)
- [Local Development Setup](docs/DEVELOPMENT_SETUP.md)
- [Testing & QA](docs/TESTING.md)
- [Deployment & Infrastructure](docs/DEPLOYMENT.md) & [Backup & Recovery](docs/DEPLOYMENT_AND_BACKUP.md)
- [Changelog](CHANGELOG.md) | [Contributing](CONTRIBUTING.md) | [Security Policy](SECURITY.md) | [Code of Conduct](CODE_OF_CONDUCT.md)

### GitHub Links
- [Repository Homepage](https://github.com/anandakrishnano-bit/Certificate-generator)
- [Issues](https://github.com/anandakrishnano-bit/Certificate-generator/issues) | [Bug Report](https://github.com/anandakrishnano-bit/Certificate-generator/issues/new?template=bug_report.md) | [Feature Request](https://github.com/anandakrishnano-bit/Certificate-generator/issues/new?template=feature_request.md)
- [Pull Requests](https://github.com/anandakrishnano-bit/Certificate-generator/pulls)
- [GitHub Actions (CI/CD)](https://github.com/anandakrishnano-bit/Certificate-generator/actions)
- [Releases](https://github.com/anandakrishnano-bit/Certificate-generator/releases) *(no formal tagged releases published yet)*
- [Security Advisories](https://github.com/anandakrishnano-bit/Certificate-generator/security) *(requires enabling in GitHub repository settings if not yet active)*

---

## 8. Troubleshooting, Limitations & Roadmap
- **Troubleshooting:** See Section O of [MAINTAINERS_GUIDE.md](MAINTAINERS_GUIDE.md).
- **Known Limitations:**
  - On Render's free tier without S3/R2 configured (`S3_*` env vars), uploaded PDFs/workbooks are stored on ephemeral local disk and must be re-uploaded after container restarts.
  - External SMTP (`EMAIL_HOST`) is required for production email delivery of student OTPs and faculty password-reset notices; local dev displays a dev OTP preview when SMTP is unconfigured.
  - Custom subdomain routing (`student.u-cert.<domain>`, `faculty.u-cert.<domain>`, `admin.u-cert.<domain>`) requires purchasing a domain and configuring DNS + TLS.
- **Planned / Future Roadmap (Not Yet Implemented):**
  - Automated CI frontend unit/E2E browser tests (Playwright/Vitest).
  - External SMS OTP gateway integration.
  - Formal GitHub tagged releases.

## 9. License
No open-source or proprietary license file (`LICENSE`) has been selected yet. Contact the repository owner before redistributing or deploying.
