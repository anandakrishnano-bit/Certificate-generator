# U-CERT Quality & System Audit

**Last Updated:** 2026-12-14  
**Status:** Verified (`pytest`: 29/29 passed; `tsc && npm run build`: passed; synthetic load test: 0% errors up to 100 concurrent requests; live Ubuntu Server HTTPS/PostgreSQL & Chromium DOM verification passed)

## 1. Functional & Architecture Audit Summary

| ID | Area | Finding | Resolution |
| --- | --- | --- | --- |
| AUD-01 | Authentication | `StudentLoginInitiateView` leaked `dev_verification_code` whenever `EMAIL_HOST` defaulted to `"localhost"` even with `DEBUG=False`. | Restricted `dev_verification_code` to `settings.DEBUG or settings.EXPOSE_DEV_OTP` (never enabled in `production.py`). |
| AUD-02 | Rate Limiting & IP | `get_client_ip()` trusted `X-Forwarded-For` unconditionally from any client. | Restricted forwarded-header trust to `TRUSTED_PROXY_IPS` (`127.0.0.1`, `::1`, or configured reverse proxy). |
| AUD-03 | Concurrency & State Machine | `FacultyRequestDecisionView` & `AdminRequestDecisionView` lacked `select_for_update()`, `version` optimistic locking, and terminal-state transition guards. | Added `transaction.atomic()`, `select_for_update()`, `CertificateRequest.version`, and strict mutable-status guards returning `409 Conflict`. |
| AUD-04 | RBAC / IDOR | Faculty detail, edit, and generation views omitted `allowed_departments` and `event_id` checks. | Extended `faculty_has_perm()` with `department` filtering and enforced both `event_id` and `department` across faculty endpoints. |
| AUD-05 | PDF Serials & Locks | `allocate_next_serial()` had a concurrent race condition and `reissue` deleted prior `IssuedCertificate` before rendering. | Reserved serials via short `select_for_update()` on `CertificateType`; PDF rendering runs outside DB locks; `reissue` replaces atomically after rendering succeeds. |
| AUD-06 | Master Excel | Duplicate registration numbers overwrote valid `StudentMasterRecord` rows; field key updates could raise `500 IntegrityError`. | Preserved first valid row on duplicate registration numbers; added case-insensitive lookup and unique-key validation returning `400`. |
| AUD-07 | Background Jobs | `BackgroundJob` lacked retries, stale-heartbeat recovery, cancellation checks, and dedicated OS worker mode. | Added `QUEUED -> PROCESSING -> COMPLETED/RETRYING/FAILED/CANCELLED`, idempotency keys, `manage.py run_worker`, and `WorkerHeartbeat`. |
| AUD-08 | Observability & Health | No `LOGGING` dict, no correlation IDs, and shared `.health_probe` filename caused 20–58% failures under concurrent `/api/health/` load. | Added `unicert_exception_handler` with `X-Correlation-ID`, structured `LOGGING`, `/api/admin/system-metrics/`, and unique per-probe `.health_probe_<uuid>`. |
| AUD-09 | Backups & Recovery | `backup_service.py` skipped PostgreSQL and remote S3/R2 objects and had no restore command. | Added PostgreSQL `pg_dump` / `dumpdata` JSON + S3/R2 coverage, retention pruning, `backup_portal`, and `restore_portal`. |
| AUD-10 | Frontend Reliability | `FacultyPortal.tsx` read `st.result.succeeded` instead of `generated`, lacked poll `try/catch` and `busyAction` guards, and mobile topbar clipped. | Fixed job result mapping, added `try/catch` + `busyAction`, surfaced `correlation_id` in `api/client.ts`, and improved `< 768px` CSS rules. |
