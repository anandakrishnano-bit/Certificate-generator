# CMS Maintainers Guide

**CMS (Certificate Management System)** — Comprehensive technical handbook for future maintainers.

---

## A. Project Introduction
- **Purpose:** CMS manages the end-to-end university certificate lifecycle: student applications, supporting documents, faculty verification against official records, administrator approval & issuance authority, encrypted PDF generation, and tamper-evident auditing.
- **Intended Users & Portal Separation:**
  - **Students** (`student.*` or `/student`): Password-free login via Register Number + normalized Full Name verified strictly against active Master Data; submit requests, respond to additional-info requests, download issued certificates.
  - **Faculty** (`faculty.*` or `/faculty`): Review incoming requests, inspect the 7-section side-by-side verification viewer, flag database mismatches, request info, approve/reject, and run authorized batch verification.
  - **Administrators** (`admin.*` or `/admin`): Full governance over user accounts, faculty permissions, password-reset approvals, master Excel / local connector, PDF templates, certificate types/questions, final certificate approval, issuance, revocation, and audit logs.

---

## B. Architecture
See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the Mermaid system diagram and portal isolation design.
- **Backend:** Django 5.1 + Django REST Framework (`backend/config/`, `backend/apps/`).
- **Frontend:** React 18 + TypeScript + Vite (`frontend/src/`), code-split via `React.lazy()` so each portal loads only its own bundle.
- **Database:** PostgreSQL (`psycopg` v3) in production (`config/settings/production.py`), SQLite in dev/testing.
- **Private Storage:** `apps/accounts/storage_backend.py` (`PrivateObjectStorage`) supports S3/Cloudflare R2 via `boto3` or local `PRIVATE_STORAGE_ROOT`, encrypted at rest using AES-256-GCM envelope encryption (`apps/accounts/crypto_utils.py`).
- **Local Excel Connector:** `local_connector/` runs on the administrator's computer, builds a local SQLite index (`.unicert_index.sqlite3`) from the master `.xlsx`/`.xlsm` without modifying it, and serves scoped, HMAC-signed lookups.

---

## C. Directory and File Guide
| Path | Purpose & Ownership | Dependencies / Maintainer Notes |
|---|---|---|
| `backend/config/settings/` | `base.py`, `development.py`, `production.py`, `testing.py` | Controls `SESSION_COOKIE_DOMAIN = None`, portal hostnames, DB, and S3. Never commit real secrets. |
| `backend/config/urls.py` | Root API routing + production SPA fallback | Every `/api/...` endpoint is registered here. |
| `backend/apps/accounts/` | Users, `FacultyPermission`, `PasswordResetRequest`, `StudentLoginChallenge`, `UserSession`, MFA, `SecurityHeadersAndSessionMiddleware` | `middleware.py` enforces host-to-role isolation, session revocation, CSP, and optional Admin CIDR isolation. |
| `backend/apps/certificates/` | `Event`, `CertificateType`, `QuestionDefinition`, `CertificateRequest`, `IssuedCertificate`, `BackgroundJob`, `pdf_service.py`, `verification_engine.py` | Core workflow, side-by-side comparison, and PyMuPDF/ReportLab/pikepdf generator. |
| `backend/apps/masterdata/` | `MasterWorkbook`, `CertificateField`, `StudentMasterRecord`, `MasterDataRetentionPolicy`, `PortalConfiguration`, `LocalConnectorConfig`, `ConnectorDevice`, `RecordVerificationBatch`, `excel_engine.py`, `connector_service.py`, `lifecycle_service.py` | Enforces master Excel privacy, Master-Data-Only student truth, per-field RBAC, and cohort retention/archival/deletion lifecycle (`manage.py master_data_lifecycle`). |
| `backend/apps/audit/` | `AuditLog` (SHA-256 hash-chained), `Notification`, `SystemIncident`, `backup_service.py`, `observability.py`, `server_ops.py` | `AuditLog` is immutable (`save()`/`delete()` raise `PermissionError` on existing rows). Online Admin service status vs. LAN-only host hardware/SSH telemetry. |
| `local_connector/` | `index_engine.py` (`LocalExcelIndex`) & `server.py` (`ThreadingHTTPServer` + `ConnectorSecurityState`) | Runs on admin workstation; validates HMAC, 60s timestamp, nonce replay, rate limit, and `max_batch_size`. |
| `frontend/src/` | `App.tsx`, `api/client.ts`, `hooks/usePortalSync.ts`, `components/` (`PortalShell`, `DataTable`, `CmsLoader`, `CampusVisual`, `ServerOfflineScreen`, `MasterLifecyclePanel`, `ServerOpsPanel`), `pages/` (`LoginPage`, `StudentPortal`, `FacultyPortal`, `AdminPortal`), `styles/cms.css` | `api/client.ts` handles CSRF, network errors, offline events (`cms:server-offline`), and `cms:session-expired` on `401`. |
| `deploy/` | `nginx_laptop_https.conf`, `nginx_tls_waf.conf`, `cloudflared-config.yml.example`, `systemd/*.service`, `systemd/*.timer`, `setup_laptop_ubuntu.sh` | Update sample domain placeholders via env/Nginx before production TLS deployment. |

---

## D. Database Documentation
See [docs/DATABASE.md](docs/DATABASE.md) for the complete ER diagram and model field reference.
- **Deletion Behaviour:** `AdminUserDetailView.delete` defaults to **soft deletion** (`is_deleted=True`, `is_active=False`, `deleted_at`, `deleted_by`, active `UserSession`s revoked) so historical `CertificateRequest`, `IssuedCertificate`, and `AuditLog` records remain intact. `?permanent=true` is blocked (`409`) if historical records exist. Self-deletion and last-active-admin deletion are always blocked (`400`).
- **Migrations:** Always run `python manage.py makemigrations` and `python manage.py migrate`. Never edit already-applied migrations.
- **Backups:** See [docs/DEPLOYMENT_AND_BACKUP.md](docs/DEPLOYMENT_AND_BACKUP.md).

---

## E. Authentication and Permissions
- **Students:** Direct verification via `StudentLoginInitiateView` (`/api/auth/student/initiate/`), matching `registration_number` (preserving leading zeros) and normalized `full_name` strictly against non-archived `StudentMasterRecord` data (`is_archived=False`). Student `full_name`, `department`, and `email` synchronize automatically from Master Data.
- **Faculty & Administrators:** `LoginView` (`/api/auth/login/`) with Argon2id passwords, progressive lockout, and TOTP MFA / single-use backup codes.
- **Faculty Password Reset:** `ForgotPasswordRequestView` creates a `PENDING` `PasswordResetRequest` (uniform `200` response prevents enumeration). Admin approves/rejects via `/api/admin/password-reset-requests/<id>/decision/`. `PasswordResetConfirmView` validates the single-use hashed token, revokes all `UserSession`s, and preserves MFA.
- **Adding a New Role or Permission:**
  1. Add fields to `UserRole` or `FacultyPermission` in `backend/apps/accounts/models.py` and migrate.
  2. Update `faculty_has_perm()` in `apps/accounts/permissions.py` and `_serialize_user()` in `apps/accounts/views.py`.
  3. Enforce the check in the target Django `APIView` (never only in React).

---

## F. Certificate Workflow
See [docs/CERTIFICATE_WORKFLOW.md](docs/CERTIFICATE_WORKFLOW.md) for the Mermaid state diagram, per-certificate-type workflow flags (`require_faculty_approval`, `require_admin_approval`, `allow_direct_admin_approval`, `faculty_can_generate`), duplicate-generation blocking (`409`), controlled reissue, and revocation.

---

## G. Master Excel and Official Data
- **Privacy Boundary:** Master workbooks are either encrypted at rest with AES-256-GCM in private storage (`MasterWorkbook`) or kept exclusively on the administrator's workstation behind `local_connector/server.py`. Neither faculty nor students can download the complete workbook (`ExportMasterRecordsView` returns `403` for non-Admins).
- **Large Datasets:** `LocalExcelIndex` indexes 100k+ rows into a local SQLite table with `reg_no_key` and `(department_norm, reg_no_key)` indexes, preserving leading zeros and Unicode names, and flagging duplicates/missing register numbers.
- **Comparison Engine:** `apps/certificates/verification_engine.py` compares student answers against explicitly mapped official fields (`QuestionDefinition.mapped_field_key`), normalizing harmless whitespace/case/boolean/date differences while never treating missing values as a match.
- **Connector Unavailability:** When `LocalConnectorConfig.is_enabled` is `True` and the connector is offline, verification reports `connector_available: false`, blocks approval (`503`) if `require_verification_for_approval` is `True`, and allows saving pending remarks.

---

## H. PDF Generation
- Implemented in `backend/apps/certificates/pdf_service.py`:
  - `inspect_and_store_template()`: Parses `{{KEY}}` placeholders and page dimensions via PyMuPDF.
  - `render_template_pdf_bytes()` / `render_template_preview_png()`: Redacts placeholder tokens, measures text width with ReportLab/fontTools, dynamically scales font size to fit bounding boxes, and validates with `pikepdf` + `PyMuPDF` that zero `{{...}}` tokens remain.
- **Troubleshooting PDF Issues:**
  - *Missing template error (`Private object not found`):* On ephemeral hosting (e.g. Render free tier without S3), container restarts wipe local disk. Use **Re-upload PDF** in **Admin → PDF Templates** or configure `S3_*` persistent storage.
  - *Text overflow / clipping:* Adjust placeholder `max_width` / `font_size` in **Admin → PDF Templates → Configure & Preview**.

---

## I. Frontend Maintenance
- `frontend/src/App.tsx` detects the portal from hostname (`student.*`, `faculty.*`, `admin.*`), path (`/student`, `/faculty`, `/admin`), or `/api/portal/context/`, and lazy-loads only that portal's component.
- `frontend/src/api/client.ts` injects `X-CSRFToken`, handles network errors cleanly, and dispatches `cms:session-expired` on `401`.
- `frontend/src/components/CmsLoader.tsx` provides `CmsTopProgress`, `CmsInlineSpinner`, `CmsSkeletonTable`, and `CmsProgressBar`.
- `frontend/src/hooks/usePortalSync.ts` manages non-reloading hash-persisted tab navigation, `AbortController` request cancellation, and `/api/events/pulse/` updates.

---

## J. Backend Maintenance
- Views use DRF `APIView` with explicit `permission_classes` (`IsActivePortalUser`, `IsStudentRole`, `IsFacultyOrAdmin`, `IsAdminRole`).
- Large lists (`AdminUserListCreateView`, `FacultyRequestListView`, `AdminAuditLogView`, `AdminRequestListView`) support server-side pagination and `select_related` / `prefetch_related` to avoid N+1 queries.
- Background batch PDF generation runs via `apps/certificates/jobs.py` (`BackgroundJob`), and batch record verification runs via `RecordVerificationBatch` (running inline when `connection.in_atomic_block` is true in SQLite tests).

---

## K. Local Development Setup
See [docs/DEVELOPMENT_SETUP.md](docs/DEVELOPMENT_SETUP.md) for exact Windows PowerShell and Linux/macOS commands.

---

## L. Testing and Quality Assurance
See [docs/TESTING.md](docs/TESTING.md) for all test suites, `pytest -v`, `npm run build`, and the pre-merge checklist.

---

## M. Deployment and Infrastructure
See [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) and [docs/MAINTENANCE.md](docs/MAINTENANCE.md) for the native Ubuntu 24.04 LTS Server stack (`systemd` `unicert-web` + `unicert-worker`, Nginx TLS, PostgreSQL, `cloudflared` tunnel, logrotate, UFW/Fail2ban) and GitHub Actions (`.github/workflows/ci_deploy.yml`).

---

## N. Security Maintenance
See [docs/SECURITY.md](docs/SECURITY.md) and [SECURITY.md](SECURITY.md) for secret management, key rotation (`/api/admin/security/rotate-keys/`), audit chain verification (`/api/admin/audit-logs/verify/`), and incident handling.

---

## O. Common Problems and Troubleshooting
| Symptom | Likely Cause | Safe Resolution |
|---|---|---|
| `Private object not found: templates/<id>.pdf` | Ephemeral container restart wiped local `private_storage/` | Click **Re-upload PDF** in **Admin → PDF Templates**, and configure `S3_*` env vars for persistence |
| `403 Forbidden` on `/api/admin/*` or `/api/faculty/*` | Accessing wrong portal host or insufficient `FacultyPermission` | Sign in on the matching portal (`/admin`, `/faculty`) and verify `FacultyPermission` |
| `503` when Faculty clicks Approve | Local Excel connector is enabled but offline | Start `local_connector.server` on admin workstation or save pending remarks instead |
| `409 Conflict` on Generate Certificate | Certificate already issued for this request | Use **Controlled Reissue** or **Revoke** in Admin Certificate Approvals |
| Student login returns `401` | Name/Reg No mismatch or absent from `StudentMasterRecord` | Verify exact register number (including leading zeros) and full name in master records |

---

## P. Future Development Rules
- Preserve host-only cookies (`SESSION_COOKIE_DOMAIN = None`) and backend RBAC on every new endpoint.
- Keep `main` green: both `pytest -v` and `npm run build` must pass before merging.
- Never commit `.env`, `.key`, `.sqlite3`, `private_storage/`, or real student data.
- Update `CHANGELOG.md` and relevant `docs/*.md` files when adding features or changing models/APIs.

---

## Q. Handover Checklist
- **First-Day:** Clone repo, follow `docs/DEVELOPMENT_SETUP.md`, run `pytest -v` and `npm run build`.
- **First-Week:** Review `docs/ARCHITECTURE.md`, `docs/DATABASE.md`, `docs/SECURITY.md`, and `backend/config/settings/production.py`.
- **External Dependencies:** GitHub repo (`anandakrishnano-bit/Certificate-generator`), dedicated Ubuntu 24.04 Server (`unicert-web` + `unicert-worker`), PostgreSQL (`DATABASE_URL`), optional S3/R2 bucket or private encrypted directory (`PRIVATE_STORAGE_ROOT`), optional Cloudflare Tunnel (`cloudflared`), and optional administrator workstation running `local_connector.server`.
- **Emergency Recovery:** Rotate compromised keys via `/api/admin/security/rotate-keys/`, revoke sessions via `/api/admin/users/<id>/revoke-sessions/`, and verify audit integrity via `/api/admin/audit-logs/verify/`.
