# Changelog — CMS (Certificate Management System)

All notable changes to **CMS (Certificate Management System)** are documented here.

## [2026-12-21] — Simplified Student & Faculty Login, All-White UI & Backup/Erase Switch
### Added / Changed
- **Segmented DataTables Pagination (`PaginationControls.tsx`, `DataTable.tsx`, `AdminPortal.tsx`, `MasterLifecyclePanel.tsx`, `cms.css`):**
  - Replaced basic single-number page indicator with crisp DataTables segmented controls (`Previous`, 7-slot numeric range with `...` ellipsis boundaries, active blue highlight, and `Next`) across all tables and Master Data viewers.
- **Zero-Seed Fresh Startup & End-to-End Error/Inspect Sanitization (`excel_engine.py`, `masterdata/views.py`, `certificates/views.py`, `audit/views.py`, `exceptions.py`, `urls.py`, `client.ts`, `CmsErrorBoundary.tsx`, `ServerOpsPanel.tsx`, `vite.config.ts`):**
  - Removed automatic seeding of default certificate fields on startup and `GET /api/admin/fields/` so fresh or wiped servers remain completely blank (no pre-seeded fields or templates) while keeping Administrator accounts unchanged.
  - Added React error boundary (`CmsErrorBoundary`), disabled production source maps (`sourcemap: false`), suppressed unauthenticated `/api/auth/me/` 403 polling noise on login (`PortalContextView.authenticated`) and repeated LAN-only telemetry polling over public tunnels, stripped filesystem paths from backup HTTP responses, and hardened backend/frontend exception sanitizers so crashes and invalid inputs never expose tracebacks, SQL, keys, or internal details.
- **Cross-Portal Navigation Links (`portalLinks.ts`, `LoginPage.tsx`, `PortalShell.tsx`, `cms.css`):**
  - Student Portal shows a direct link to the Faculty Portal (`/faculty`) with zero Administrator Portal links exposed.
  - Faculty Portal shows direct links to the Student Portal (`/student`) and Administrator Portal (`/admin`) with no redundant Faculty link.
  - Administrator Portal shows direct links to the Student Portal (`/student`) and Faculty Portal (`/faculty`), and authenticated sidebar portal switches sign out cleanly before redirecting.
- **Direct Student & Faculty Authentication (`accounts/views.py`, `LoginPage.tsx`, `FacultyPortal.tsx`, `AccountSecurityPanel.tsx`):**
  - Simplified Student login to Register Number and Full Name only (verified against active Master Data; removed passcode, email verification, and OTP challenge steps).
  - Simplified Faculty login to Staff ID and Password only with no secondary TOTP/MFA authorization (Admin mandatory TOTP MFA enforcement preserved).
  - Removed the `Access Information` side panel across Student, Faculty, and Administrator login screens.
- **All-White Institutional UI (`ServerOpsPanel.tsx`, `cms.css`, `index.html`):**
  - Removed the black/dark-vs-light theme toggle and all dark classes from `ServerOpsPanel.tsx`, switched the sidebar palette to crisp white (`#ffffff`), and enforced `<meta name="color-scheme" content="light" />`.
- **Full Encrypted Backup Manager & Selective Erase Switch (`ServerBackupManager.tsx`, `audit/views.py`, `backup_service.py`, `masterdata/views.py`, `MasterLifecyclePanel.tsx`):**
  - Added Admin backup archive listing, integrity verification, re-auth-protected encrypted `.ucbak` download, PostgreSQL/SQLite restoration, and a separate `Clear Backups` (`CLEAR BACKUPS`) control.
  - Added an armed Erase Switch (`#cms-erase-switch-toggle`) to `AdminWipeOperationalDataView` UI that erases operational records/files while preserving Admin & Faculty management accounts, all `FacultyPermission` powers, saved `.ucbak` backups, and `AuditLog` entries.

## [2026-12-16] — Corporate ERP Login Redesign (#3C8DBC / #F39C12) & Optional Toshiba Home-Server Power Monitoring
### Added / Changed
- **Formal Institutional ERP Login (`LoginPage.tsx`, `cms.css`, `index.html`, `manifest.webmanifest`):**
  - Replaced SaaS-styled split graphics (`CampusVisual.tsx` removed) with a formal corporate ERP login frame using `#3C8DBC` / `#367FA9` / `#F39C12` palette tokens across all portals, neutral `#EEF1F5` workspace background, structured institutional access table, rectangular inputs, and unmodified supplied official college PNG crest/banner.
- **Optional Home-Server AC & Battery Telemetry (`home_server_power.py`, `server_ops.py`, `ServerOpsPanel.tsx`, `base.py`, `docs/PRODUCTION_CLEANUP_CHECKLIST.md`):**
  - Added isolated, read-only Linux `/sys/class/power_supply/` telemetry reader gated by `ENABLE_LAPTOP_POWER_MONITOR` (`auto` disables in `PRODUCTION` unless explicitly opted in) and LAN-only Admin permissions (`IsPrivateLanAdmin`).
  - Added compact AC/battery status, charge %, runtime/charging time estimates, battery health/capacity metrics, and non-repeating `25%` / `10%` low-battery warnings inside the Admin **Home Server Ops** tab (`test_home_server_power.py`).
- **Strict Portal Separation (`LoginPage.tsx`, `PortalContextView`, `test_separate_portals.py`):**
  - Removed cross-portal Admin/Faculty links from Student login and omitted `admin`/`faculty` entries from `/api/portal/context/` on Student/default routes.

## [2026-12-15] — CMS Rebranding & Official Institutional Logo Integration
### Added
- **Official Product Rebranding (`CMS` — Certificate Management System):**
  - Replaced user-facing `U-CERT` / `UniCertPortal` product identity across frontend (`index.html`, `manifest.webmanifest`, `sw.js`, `App.tsx`, `PortalShell.tsx`, `LoginPage.tsx`, `ServerOfflineScreen.tsx`, `ServerOpsPanel.tsx`, `api/client.ts`), CSS (`cms.css`), loader components (`CmsLoader.tsx`), backend TOTP issuer / email verification templates, CLI descriptions, and documentation (preserving OS-level service/path names such as `unicert-web`, `/etc/unicert/`, and `/var/lib/unicert/` for runtime compatibility).
- **Official College PNG Branding (`frontend/public/branding/`):**
  - Integrated exact, unmodified official PNG emblems (`college-crest.png` in portal topbar/favicon/manifest/login identity badge and `college-banner.png` in the login masthead).

## [2026-12-15] — Security Audit Remediations, Mandatory Admin MFA, Staging Portability & Offline Recovery
### Added
- **Mandatory Administrator TOTP MFA & Account Security UI (`AdminPortal.tsx`, `App.tsx`, `accounts/views.py`, `accounts/permissions.py`):**
  - Enforced mandatory TOTP MFA and forced initial password changes across all Administrator accounts at the backend permission layer (`validate_portal_security_state`) and frontend onboarding gates.
  - Added single-use Argon2id backup recovery codes (`TOTPBackupCode`), MFA rotation re-authentication, `last_totp_step` atomic replay prevention, and shared lockout throttling (`LoginAttempt` / `locked_until`) across `LoginView`, `ChangePasswordView`, `MfaEnableView`, `ReauthenticateView`, and inline explicit re-authentication.
- **Full-Screen Server Offline Recovery UI (`ServerOfflineScreen.tsx`, `api/client.ts`, `App.tsx`):**
  - Added full-viewport server-offline detection and recovery screen on network unreachable, timeout, or `502`/`503 service_unavailable`/`504` gateway errors with manual and periodic `/api/health/` reconnect probes.
- **Portable Environment Labeling & Production Cutover Docs (`base.py`, `PortalContextView`, `PortalShell.tsx`, `LoginPage.tsx`, `docs/PRODUCTION_CLEANUP_CHECKLIST.md`, `docs/SERVER_MIGRATION_GUIDE.md`):**
  - Added server-driven `ENVIRONMENT_LABEL` (`STAGING / TESTING` vs `PRODUCTION`) surfaced across structured logs, API context, login, and portal headers with zero hardcoded server hosts/tunnel URLs in application source code.
  - Documented portable server provisioning, Toshiba-to-production migration, and pre-production staging cleanup steps.
- **Master Dataset Lifecycle, Question Builder & Inspection Controls (`masterdata/`, `certificates/`, `verification_engine.py`, `jobs.py`):**
  - Enforced Faculty `allowed_view_field_keys`, `LocalConnectorConfig.is_enabled` routing, and `mapped_workbook_id` scoping inside `verification_engine.py`.
  - Added `STORAGE_DELETE` retryable `BackgroundJob` for permanent workbook purge storage cleanup and reversible `RunPython` `import_status` backfill in `masterdata/0004`.
  - Added `QuestionManageView` ReDoS regex validation, student-role redaction of internal question mapping/eligibility metadata, explicit `explicit_reauth_at` separation from initial login/password-change/MFA setup, atomic last-active-admin protection in `AdminUserDetailView`, and student passcode recovery session revocation.
  - Added Linux TrueType metric-equivalent font fallbacks (`Times New Roman` -> `Liberation Serif`, `Arial`/`Helvetica` -> `Liberation Sans`) in `pdf_service.py` alongside expanded security/concurrency tests (`45 passed` on SQLite & PostgreSQL 16).

## [2026-12-15] — Zero-Cost Ubuntu 24.04 Testing Deployment & Cloudflare Quick Tunnel Support
### Added
- **Zero-Cost Ephemeral Public Testing Support (`deploy/`, `production.py`, `LoginPage.tsx`):**
  - Added loopback-only Nginx tunnel origin (`127.0.0.1:8080` in `nginx_lan.conf` sharing `/etc/nginx/snippets/unicert-app.conf`) with `real_ip_header CF-Connecting-IP` so rate limits, 15 MB upload caps, security headers, and real visitor IPs stay enforced behind `cloudflared`.
  - Added opt-in `ENABLE_QUICK_TUNNEL=true` support in `backend/config/settings/production.py` (`false` by default) to allow ephemeral `.trycloudflare.com` origins cleanly when enabled, plus `.trycloudflare.com` same-origin path routing in `LoginPage.tsx`.
  - Added disabled-by-default `deploy/systemd/unicert-quick-tunnel.service`, zero-cost `deploy/home_server/install_cloudflared.sh`, and `ucert-ctl tunnel-start|stop|restart|status|url`.
  - Fixed `unicert-healthcheck.service` probe header (`X-Forwarded-Proto: https`) so `SECURE_SSL_REDIRECT=True` returns `200 OK`.
  - Updated `.env.example` with restrictive testing placeholders (`ENABLE_QUICK_TUNNEL=false`, `ALLOW_WEB_POWER_OPS=false`) and created comprehensive Ubuntu installation, LAN testing, Quick Tunnel, firewall/services, backup/recovery, and troubleshooting documentation in `docs/`.

## [2026-12-14] — Institutional Architecture, Master Data Lifecycle, Responsive UI & Home-Server Deployment
### Added
- **Master Data Retention, Archival & Controlled Deletion** (`apps/masterdata/lifecycle_service.py`, `MasterDataRetentionPolicy`, `manage.py master_data_lifecycle`, `MasterLifecyclePanel.tsx`):
  - Dynamic cohort filtering across Graduation Batch, Graduation Year, Department, Registration Numbers, and Lifecycle State (`active`/`archived`/`all`).
  - Pre-execution dry-run preview showing exact affected counts, active pending-request guards, issued certificate/historical preservation blockers, and configurable post-graduation retention periods (`retention_years`).
  - Transactional cohort archival/restoration (`is_archived`, automatic student login deactivation on archival), elevated password re-auth + explicit confirmation phrase for permanent deletion, tamper-evident `AuditLog` tracking, and complete preservation of original encrypted `MasterWorkbook` files.
- **Database-Backed Institutional Configuration** (`PortalConfiguration`, `/api/admin/portal-config/`):
  - Replaced hardcoded institutional prefixes, default department codes, and placeholder sample data with Admin-configurable database persistence across certificate numbering and template live previews.
- **Dedicated Linux Server Architecture & Live Operations** (`deploy/`, `apps/audit/server_ops.py`, `apps/audit/observability.py`, `apps/certificates/jobs.py`, `manage.py run_worker`):
  - Persistent crash-recoverable `BackgroundJob` queue with `WorkerHeartbeat`, idempotency keys, exponential backoff retries, stale-job recovery, and failure incidents (`SystemIncident`).
  - `AdminAppServiceStatusView` (`/api/admin/app-services/`), `/api/admin/system-metrics/`, and `AdminIncidentListView`/`ResolveView` for remote online Admin service monitoring and safe app recovery, while keeping host OS hardware telemetry, SSH/sys logs, and machine power operations restricted to Private LAN (`IsPrivateLanAdmin` + `ALLOW_WEB_POWER_OPS=false`).
  - Live **Server Operations Panel** (`ServerOpsPanel.tsx`) and automated encrypted backups (`backup_portal`, `restore_portal`, systemd timers, logrotate, UFW/Fail2ban setup scripts).
- **Real-Time Tab Synchronization & Multi-Viewport Responsive Polish** (`usePortalSync.ts`, `PortalShell.tsx`, `ucert.css`):
  - Hash-persisted non-reloading tab switching with `AbortController` race cancellation and `/api/events/pulse/` background sync.
  - Mobile drawer navigation verified cleanly from `320px` to `1280px` with zero unintended horizontal overflow.
- **Readable Dashboards & Alternating Grey/White Tables** (`ucert.css`, `FacultyPortal.tsx`, `AdminPortal.tsx`):
  - Added KPI summary cards, plain-language workflow stage tables, grouped student/request cells, and consistent alternating `#ffffff` / `#f2f4f7` zebra striping across all portal tables.
- **Expanded Verification Suite:** Added `test_master_data_retention_and_no_hardcoding.py`, `test_pulse_lan_guard_and_pdf_fidelity.py`, `test_background_jobs_and_health.py`, `test_backup_and_restore.py`, `test_concurrency_and_state_machine.py`, `test_error_handling_incidents_and_recovery.py`, and `tests/load_test.py` (`28 passed` in pytest).

### Changed
- **Strict Master-Data-Only Student Sourcing:** Student login (`/api/auth/student/initiate/`), profile details (`/api/student/profile/`), request submission/serialization, and PDF generation resolve student identity and attributes strictly from active `StudentMasterRecord` entries imported from encrypted Master Workbooks; student login uses password-free Register Number + Full Name verification without OTP.
- **Exact PDF Template Fidelity & Alignment:** Improved metric-based fitting (`PyMuPDF`, `fontTools`, `pikepdf`), vertical alignment (`top`/`middle`/`baseline`), bold/italic/underline preservation, overlap detection, and side-by-side Original vs. Generated PNG preview diagnostics.
- **Branding Standardization:** Removed all legacy `SIS` / `KARE` identifiers, renamed `SisLoader.tsx` -> `UcertLoader.tsx` and `sis-kare.css` -> `ucert.css`.

### Removed
- Removed obsolete PaaS/Docker/Neon deployment files superseded by the native Ubuntu Server architecture: `render.yaml`, `Dockerfile`, `neon.ts`, `.neon`, root `package.json`/`package-lock.json`, `docs/FREE_CLOUD_HOSTING_EVALUATION.md`, and the Render job from `.github/workflows/ci_deploy.yml`.

## Historical Commits
- `2dc54a4` — Fix portal footer links on onrender.com and add template re-upload/delete recovery
- `5a22048` — Fix GitHub Actions secrets expression in ci_deploy.yml
- `a68b35e` — Implement U-CERT rebranding, verification viewer, local connector, admin approval authority, and separate portals
- `2e6cde5` — Wire Neon PostgreSQL, upgrade PDF text fitting & live preview, fix responsive UI
- `b06eba9` — Add bootstrap_admin, Faculty job progress/edit, Admin question & numbering UI, PWA registration
- `2b29b9d` — Initial commit
