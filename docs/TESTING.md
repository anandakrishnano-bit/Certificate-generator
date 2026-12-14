# U-CERT Testing & Verification

## Automated Backend Suite (`pytest`)
Run from repository root:
```powershell
UniCertPortal\.venv\Scripts\python.exe -m pytest UniCertPortal/backend -q
```
**Latest Verified Result:** `28 passed` (0 failed, 0 skipped).

### Test Suites
- `tests/test_admin_approval_authority.py`: Dual-approval gates, faculty generation restrictions, revocation, controlled reissue.
- `tests/test_attachment_and_template_recovery.py`: Attachment upload/RBAC download and template recovery.
- `tests/test_background_jobs_and_health.py`: External worker claim/execute, idempotency keys, cancellation, stale job recovery, `/api/health/` worker readiness, `/api/admin/system-metrics/` RBAC, `X-Correlation-ID`.
- `tests/test_backup_and_restore.py`: Encrypted `.ucbak` creation, SHA-256 verification, and clean-directory restoration.
- `tests/test_concurrency_and_state_machine.py`: Duplicate submission `409`, optimistic `version` conflict `409`, department IDOR `403`, duplicate Excel row preservation, concurrent `AuditLog` hash-chain integrity, proxy IP spoofing protection.
- `tests/test_error_handling_incidents_and_recovery.py`: Deadlock retries, error sanitization, persistent `SystemIncident` logging, failed job recovery.
- `tests/test_master_data_retention_and_no_hardcoding.py`: Batch/graduation-year Excel parsing, dry-run preview, dependency guards, archival/restore/permanent delete (`manage.py master_data_lifecycle`), workbook preservation, `PortalConfiguration` dynamic numbering, Master-Data-Only student sourcing, and online Admin app-service security.
- `tests/test_pdf_fitting_and_preview.py`: Metric-based font auto-sizing, overflow detection, preview/PDF parity.
- `tests/test_portal_e2e_and_security.py`: RBAC, MFA TOTP, login lockout, dynamic Excel discovery, PDF generation.
- `tests/test_pulse_lan_guard_and_pdf_fidelity.py`: `/api/events/pulse/`, online vs LAN-only Server Ops separation, side-by-side PDF overlap checks.
- `tests/test_separate_portals.py`: Host-based portal isolation.
- `tests/test_verification_connector_and_auth.py`: Side-by-side verification, batch verification, password reset, student identity login.
- `tests/test_zero_trust_security.py`: Re-auth, backup codes, session revocation, CIDR isolation, SQLi/XSS safety.

## Frontend Build Verification
```powershell
cd UniCertPortal\frontend
npm run build
```
**Latest Verified Result:** `tsc && vite build` succeeded with 0 errors.

## Synthetic Concurrency Load Test (`tests/load_test.py`)
Measured against local Django threaded server (`127.0.0.1:8019`, `/api/health/`):
- `n=10, concurrency=5`: `69.0 req/s`, median `68.85 ms`, P95 `125.38 ms`, P99 `125.38 ms`, `0.0%` errors
- `n=50, concurrency=15`: `95.6 req/s`, median `48.76 ms`, P95 `62.19 ms`, P99 `515.65 ms`, `0.0%` errors
- `n=100, concurrency=25`: `182.3 req/s`, median `63.21 ms`, P95 `532.37 ms`, P99 `538.94 ms`, `0.0%` errors
- `n=500, concurrency=50`: `194.7 req/s`, median `61.82 ms`, P95 `1110.80 ms`, P99 `2081.86 ms`, `0.6%` errors (`3/500`)
