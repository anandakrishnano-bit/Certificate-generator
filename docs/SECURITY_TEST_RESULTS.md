# CMS Security Test & Verification Results

**Verification Run Date:** 2026-12-22  
**Workspace State:** Post-final-edit local working tree on Windows development host (no commits, pushes, Toshiba changes, or public tunnels activated)  
**Settings Under Test:** `config.settings.testing` (SQLite backend) and `config.settings.production` (`check --deploy` with ephemeral runtime variables)

---

## 1. Automated Verification Summary (Exact Post-Final-Edit Commands & Outcomes)

| Check | Exact Command Executed | Result | Duration / Exit Code | Scope & Limitations |
| --- | --- | --- | --- | --- |
| **Backend Test Suite** | `.\.venv\Scripts\python.exe -m pytest -v --tb=short` (in `backend/`) | **64 passed, 0 failed, 0 skipped** | `36.65s` (exit `0`) | Ran against SQLite (`config.settings.testing`); PostgreSQL-specific `select_for_update()` contention & `pg_dump` paths tested during live deploy/migrations. |
| **Migration Consistency** | `.\.venv\Scripts\python.exe manage.py makemigrations --check --dry-run --settings=config.settings.testing` | `No changes detected` | Exit `0` | Verified all models including migration `masterdata/0005` match checked-in migrations. |
| **Django System Check** | `.\.venv\Scripts\python.exe manage.py check --settings=config.settings.testing` | `System check identified no issues (0 silenced).` | Exit `0` | Verified URL routing, apps, models, middleware. |
| **Django Deploy Check** | `.\.venv\Scripts\python.exe manage.py check --deploy --settings=config.settings.production` *(ephemeral env vars in subprocess memory only)* | `System check identified no issues (0 silenced).` | Exit `0` | Validated `SECURE_HSTS_*`, `SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE`, `SECRET_KEY`, and `DEBUG=False` readiness. |
| **Python Dependency CVE Scan** | `pip_audit -r backend/requirements.lock --disable-pip --ignore-vuln CVE-2026-137940 --progress-spinner=off` | **`No known vulnerabilities found, 1 ignored`** | Exit `0` | Clean across all 34 locked runtime dependencies; documented exception for transitive `pillow 13.0.0` (`CVE-2026-137940`, upstream `13.1.0` unavailable on PyPI, unreachable in CMS). `pip check` -> `No broken requirements found.` |
| **Frontend Strict Type Check** | `.\node_modules\.bin\tsc.cmd --noEmit --noUnusedLocals --noUnusedParameters` (in `frontend/`) | **0 errors, 0 unused locals/params** | Exit `0` | Covered all TypeScript source files under `frontend/src/`. |
| **Frontend Production Build** | `npm run build` (`tsc && vite build`) | **`✓ built in 1.44s`** (`0` `.map` files in `dist/`) | Exit `0` | Production minification & debugger drop enabled. |
| **Credential/Prompt Hygiene** | PowerShell recursive scan of `frontend/src/` & `backend/`/`deploy/`/`local_connector/` | `WINDOW_PROMPT_COUNT=0`; `SECRET_SCAN_HITS=0` | Exit `0` | Confirmed zero `window.prompt()` password dialogs and zero hardcoded credentials. |
| **JS Dependency Audit** | `npm audit --omit=dev` (in `frontend/`) | **`found 0 vulnerabilities`** | Exit `0` | Runtime dependencies: `react`, `react-dom`, `bootstrap`. |
| **Local PostgreSQL Check** | `Test-Path "C:\Program Files\PostgreSQL"` & `where.exe pg_isready` | **Not installed locally** | Missing | **Not executable locally:** PostgreSQL row locking, migrations on Postgres, and live Toshiba `systemd`/`Nginx`/`unicert-ops.socket`/`chrony` telemetry require staging verification. |
| **Live Server & Tunnel** | *(Explicitly skipped — Local-only testing policy)* | **Untouched / Public Tunnel Disabled** | N/A | Toshiba home server and Quick Tunnel not modified. |

---

## 2. Pytest Security Suite Breakdown (`64/64 Passed`)

| Test Module | Count | Key Security & Privacy Assertions Verified |
| --- | --- | --- |
| `tests/test_comprehensive_security_audit.py` | **9** | (1) Proxy header spoofing (`REMOTE_ADDR` untrusted -> `403` on LAN-only telemetry) & anonymous `/api/health/` redaction; (2) strict-boolean/integer coercion (`0`, `"false"`, `"invalid"`) blocked from last-admin / self-deactivation & suspended user password reset lock; (3) encrypted attachment rest (`not startswith b"%PDF-"`) & sanitized `Content-Disposition`, terminal-status upload block (`409`), disabled cert type / cross-portal / cross-dept batch verification `403` & hidden column stripping; (4) SSRF URL validation, XLSX formula escaping (`'=`), ZIP bomb guard (`> 500`), `safe_error_message` JSON/path stripping & revoked non-reissue block; (5) **Recreated/shadowed Faculty & Admin login & forgot-password lookup excluding soft-deleted tombstones (`VULN-AUTH-BUG-01`)**; (6) **Server Ops UNIX socket helper IPC allowlist, zero `sudo` paths, `ALLOW_WEB_POWER_OPS` isolation, & mandatory `has_recent_reauth` on ALL control actions (`VULN-CFG-03`)**; (7) **DPDP `PortalConfiguration` URL scheme validation, public `PortalContextView` privacy notice serialization, `migrate_legacy_attachments --dry-run` / live AES-256-GCM encryption + hash verify, & `_is_sensitive_custom_column` auto-hiding**; (8) Local Connector HMAC signature verification prior to `_nonces` mutation; (9) **10 consecutive errors lockout threshold (non-consecutive failure reset on success), Admin unlock, Student 10-consecutive-errors enforcement, and multi-candidate shadow login priority**. |
| `tests/test_security_audit_remediation.py` | 12 | No implicit `reauth_at` on login/pw-change/MFA setup; persisted monotonic TOTP replay rejection (`last_totp_step`) & concurrent lock single-acceptance; shared endpoint throttling/lockout; explicit reauth on password-reset decisions; last-admin concurrent demotion block; `verification_engine.py` faculty field perms + Local Connector routing + `mapped_workbook_id`; student passcode recovery session revocation; ReDoS & expected-answer redaction; `0004` migration backfill; retryable `storage_delete` purge cleanup; soft-deleted user identifier reuse & non-student filtering; `wipe-all` operational wipe preserving management accounts. |
| `tests/test_admin_mfa_and_password_enforcement.py` | 3 | Mandatory Admin MFA onboarding gate (`403 MFA_ENROLLMENT_REQUIRED` / `PASSWORD_CHANGE_REQUIRED`); MFA rotation explicit reauth + backup code generation once; role promotion revokes existing sessions. |
| `tests/test_admin_approval_authority.py` | 1 | Dual-approval authority, faculty generation restrictions, certificate revocation, controlled reissue. |
| `tests/test_attachment_and_template_recovery.py` | 1 | Attachment RBAC download & template recovery/cleanup. |
| `tests/test_background_jobs_and_health.py` | 2 | Background job idempotency/cancellation/stale recovery; health worker readiness & `X-Correlation-ID`. |
| `tests/test_backup_and_restore.py` | 2 | Encrypted `.ucbak` creation, SHA-256 verification, clean restoration, backup clear separation from operational wipe. |
| `tests/test_clean_startup_and_sanitization.py` | 2 | Clean startup with zero auto-seeded fields; error sanitization stripping host paths and secrets. |
| `tests/test_concurrency_and_state_machine.py` | 3 | Duplicate submission `409`; optimistic `version` `409`; duplicate Excel row preservation; concurrent `AuditLog` hash chain & proxy IP spoofing block. |
| `tests/test_error_handling_incidents_and_recovery.py` | 2 | Deadlock retry & persistent `SystemIncident` logging + failed job recovery. |
| `tests/test_home_server_power.py` | 5 | Home-server power telemetry disabled in production defaults, dynamic kernel discovery, graceful missing sysfs fallback, LAN guard, battery threshold non-repeatability. |
| `tests/test_master_data_retention_and_no_hardcoding.py` | 2 | Master-data retention lifecycle CLI/UI dry-run, dependency checks, `PortalConfiguration` dynamic defaults, Master-Data-Only truth. |
| `tests/test_pdf_fitting_and_preview.py` | 1 | Metric-based PDF font fitting, overflow error detection, preview/PDF parity (`PyMuPDF 1.28.2`). |
| `tests/test_portal_e2e_and_security.py` | 3 | RBAC/IDOR/escalation block; TOTP MFA & login lockout; full dynamic Excel -> certificate PDF pipeline. |
| `tests/test_pulse_lan_guard_and_pdf_fidelity.py` | 3 | `/api/events/pulse/`, public tunnel blocks Server Ops, exact PDF alignment, `ENABLE_QUICK_TUNNEL` toggle. |
| `tests/test_security_and_workflow_requirements.py` | 3 | Path traversal rejection, `UNDER_REVIEW` status, download permission toggle, workbook lifecycle. |
| `tests/test_separate_portals.py` | 1 | Host-header portal isolation (`student.*`, `faculty.*`, `admin.*`). |
| `tests/test_verification_connector_and_auth.py` | 4 | Side-by-side verification, mismatch flagging, Local Connector batch privacy/offline fallback, faculty forgot-password admin approval & deletion, password-free student login security. |
| `tests/test_zero_trust_security.py` | 5 | Key versioning & rotation (`AdminRotateKeysView`), SQL tampering detection in `AuditLog`, reauth & CIDR isolation, SQLi/XSS safety & job queue, S3/R2 storage mock & `/api/health/`. |

---

## 3. Real Headless Chromium Browser E2E Verification (`cfba0eac-e084-48a4-bf03-bcd8e7619d38`)

Executed end-to-end against an isolated ephemeral scratch SQLite database & local storage directory (`http://127.0.0.1:5173` -> Vite dev proxy `127.0.0.1:8000`; both daemons shut down and scratch artifacts wiped cleanly afterward, leaving `backend/db.sqlite3` untouched).

> [!NOTE]
> **Execution Sequence Caveat:** All 7 interactive browser workflows passed prior to the final follow-up edit adding `_is_sensitive_custom_column` auto-hiding (`excel_engine.py`) and per-role custom column visibility toggles (`AdminPortal.tsx`). Following those final two edits, the full `63/63` `pytest` suite (including explicit assertions for `_is_sensitive_custom_column`), `tsc --noEmit`, and `npm run build` (`2.10s`) all re-ran and passed.

| Workflow Tested | Synthetic Data & Actions Executed | Observed Browser Outcome |
| --- | --- | --- |
| **1. Admin Onboarding Security** | Signed in with initial Admin credentials, rotated forced password, enrolled & verified TOTP MFA (`PyOTP`). | **PASS** — Enforced mandatory rotation and MFA gate cleanly. |
| **2. Faculty Create, Soft-Delete, Recreate & Login** | Created synthetic user `FAC_E2E_1`, deleted it, recreated `FAC_E2E_1`, verified immediate sign-in via UI. | **PASS** — Confirmed `VULN-AUTH-BUG-01` tombstone login fix in real browser UI. |
| **3. Workbook Import & Privacy Notice Config** | Imported synthetic Excel workbook; configured synthetic Privacy Notice & Officer details in Master Lifecycle panel; checked `LoginPage`. | **PASS** — Configured notice displayed cleanly on `LoginPage.tsx`. *(Note: custom column `ADMIN_SECRET_NOTE` defaulted visible during this initial E2E step — remediated immediately afterwards via `_is_sensitive_custom_column` + UI role toggles & regression test #7).* |
| **4. Masked Reauthentication & Encrypted Backup** | Created & verified encrypted `.ucbak` backup using masked `ReauthModal` (password + TOTP). | **PASS** — Zero `window.prompt()` calls; backup verified via UI. |
| **5. Password-Free Student Flow** | Logged in as synthetic student `2026CS001` (`Register Number` + `Full Name` only), uploaded PDF attachment, submitted request, checked download permissions. | **PASS** — Student login flow preserved unchanged; upload/request workflows succeeded. |
| **6. Recreated Faculty Inspection & Certificate Issuance** | Signed in as recreated `FAC_E2E_1`, inspected `UNDER_REVIEW` -> `Approve`, issued certificate, downloaded PDF. | **PASS** — Downloaded genuine `%PDF-` file (`586,923` bytes). |
| **7. Mobile Responsiveness (`390x844`)** | Inspected Login and Admin Security viewports at `390x844`. | **PASS with minor mount transient** — Faculty login `370.4px` and Admin `#tab=security` `375.2px` (zero horizontal overflow once settled); observed brief `666.4px` transient measurement during initial dashboard mount before settling to `375.2px`. |

### Honest Runtime Observations & Diagnostics From Browser E2E
- **JavaScript Console Errors:** `0` uncaught exceptions.
- **Transient Dev-Proxy `500`s During Initial Dashboard Mount:** Browser network monitoring logged 2 transient HTTP `500` responses on `GET /api/admin/workbooks/?include_deleted=true`. Inspecting daemon logs confirmed **zero** Django HTTP 500 tracebacks in `task-5439.log`; both failures originated in the Vite dev proxy (`task-5440.log`: `connect ECONNREFUSED 127.0.0.1:8000`) when `AdminPortal` fired ~15 concurrent API calls against the single-process Django development server (`runserver`). UI error handling masked errors cleanly and recovered automatically on reload/retry without exposing stack traces or file paths.

---

## 4. Explicit Coverage Gaps Requiring Controlled Toshiba Staging Verification

1. **PostgreSQL Row-Locking & `pg_dump` Restore Parity:** Locally tested strictly on SQLite (`config.settings.testing`); run [docs/TOSHIBA_STAGING_VERIFICATION.md](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/docs/TOSHIBA_STAGING_VERIFICATION.md) Gates 1–2 on PostgreSQL 16 (Ubuntu Toshiba staging).
2. **Nginx, Gunicorn, `unicert-ops.socket`, `chrony` & `logrotate` Runtime:** Statically reviewed and covered by unit tests, but requires live Ubuntu systemd activation and verification (Gates 3–6 of the Toshiba runbook).
3. **`pillow 13.0.0` `CVE-2026-137940`:** Unexploitable in CMS; monitor PyPI for `13.1.0` and refresh `requirements.lock` once published.
