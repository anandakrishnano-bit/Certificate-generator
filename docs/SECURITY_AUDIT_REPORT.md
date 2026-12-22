# CMS Comprehensive Security, Privacy & Deployment Hardening Report

**Report Date:** 2026-12-22  
**Primary Deployment Target:** Live Internet-Accessible CMS Website (`https://rrp-wooden-closes-britain.trycloudflare.com`, hosted via Cloudflare Quick Tunnel -> Toshiba `home-server` Ubuntu 24.04.5 LTS / Nginx 1.24.0 / Gunicorn / PostgreSQL 16.16)  
**Secondary Environments:** Local Windows development tree (`config.settings.testing` SQLite) & Toshiba LAN interface (**supplementary development/staging evidence only** — never used to declare the live public deployment verified or secure).  
**Host Execution Boundary:** Strictly read-only live checks (`GET`/`OPTIONS`/TLS + non-destructive origin status read). Zero Git commits/pushes, zero live server modifications, zero synthetic DB writes, zero account resets, and zero destructive tests were performed.

> [!IMPORTANT]
> **Live Security Determination:** **LIVE AUTHENTICATED VERIFICATION `BLOCKED` / LIVE SITE NOT YET FULLY HARDENED.**  
> Direct inspection on `2026-12-22` proved that the live website (`https://rrp-wooden-closes-britain.trycloudflare.com`) still runs commit **`de104705e1ec9139a175e1bf9c2497e45c2165f7`** (`de10470`, 2026-12-21) — missing **61 modified files and 21 new hardened files** prepared locally — and currently holds zero pre-provisioned synthetic test accounts/records for non-destructive authenticated end-to-end testing. Local test passes do **not** certify live security.
>
> **Accepted Design Decision (`VULN-AUTH-DESIGN-01`):** Student passwordless login (`Register Number` + `Full Name` only) is preserved unchanged per explicit mandate and documented as an **Accepted Design Risk**.

---

## 1. Live Target State vs. Intended Source Code (`2026-12-22`)

Full read-only evidence, header outputs, TLS inspection, and the controlled live verification plan are recorded in [docs/LIVE_DEPLOYMENT_VERIFICATION.md](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/docs/LIVE_DEPLOYMENT_VERIFICATION.md).

| Verification Dimension | Live Website Observed (`2026-12-22`) | Intended Local Hardened Tree | Live Status |
| --- | --- | --- | --- |
| **Version / Commit** | **`de10470`** (`/assets/index-_7hZqmmU.js`, `Django 5.1.15`, `drf 3.17.2`, `pymupdf 2.2`, `onnxruntime 1.32.0`) | `de10470` + 61 modified / 21 new / 3 deleted files (`Django 5.2.20 LTS`, `drf 3.18.3`, `PyMuPDF 1.28.2`, SHA-256 `requirements.lock`, zero `onnxruntime`) | **Live Behind Local Tree** |
| **Hosting & Database** | Cloudflare Quick Tunnel (`trycloudflare.com`, TLSv1.3 edge, no Zero-Trust gate) -> Toshiba `home-server` Ubuntu 24.04.5 + Nginx 1.24 + **PostgreSQL 16.16** *(Legacy Render/Neon URL `sis-kare-unicert-portal.onrender.com` timed out / retired `fdd1161`)* | Same runtime architecture + systemd confinement (`NoNewPrivileges=true` + `unicert-ops.socket`), `chrony`, 180-day logs | **Identified Live** |
| **Live Public Checks Executed Today** | HTTP->HTTPS `301`, TLSv1.3 cert, `GET /student`/`/faculty`/`/admin` (`200`, `0` JS errors, `0` `.map` files, mobile `390x844` clean), `/.env`/`/.git/HEAD`/`/private_storage/` (`404`), unauthenticated `/api/*` (`403`/`404` JSON), `CF-Connecting-IP` edge reject (`1000`) | Preserved and strengthened locally | **Unauthenticated Surface Verified Read-Only** |
| **Verified Live Gaps on `de10470`** | `location /assets/` lacks security headers (`VULN-CFG-01`); anonymous `/api/health/` leaks `disk_free_mb`/`queued_jobs`/`storage` (`VULN-SEC-11`); `*.trycloudflare.com` CORS bug (`VULN-CFG-02`); `unicert-web` lacks `NoNewPrivileges=true` & `/etc/sudoers.d/unicert-ops` still exists (`VULN-CFG-03`); `VULN-AUTH-BUG-01` tombstone login defect & post-`de10470` privacy/security fixes absent | Fixed in local workspace; pending approved deployment | **Unpatched Live** |
| **Authenticated Live Workflows** | Live DB currently has only 2 real Admin accounts, `0` synthetic students, `0` faculty, `0` workbooks/templates; writes disallowed without explicit approval | Automated/local tests only (**supplementary evidence**) | **`BLOCKED` Pending Approved Deploy + Synthetic Fixtures** |

---

## 2. Executive Summary of Local Hardening Work Ready for Approved Rollout

1. **Fixed Live Staff/Admin Login Defect (`VULN-AUTH-BUG-01`):** `_resolve_login_candidate()` and `ForgotPasswordRequestView.post()` now strictly filter `is_deleted=False` with active/portal/username priority ordering so newly added or recreated Faculty/Admin credentials never collide with deleted tombstones (`pytest` + local Chromium E2E `FAC_E2E_1` passed).
2. **Eliminated Web `sudo` & Enforced Systemd Confinement (`VULN-CFG-03`):** Removed `/etc/sudoers.d/unicert-ops` and all `sudo` calls, enabled `NoNewPrivileges=true` + `ProtectSystem=strict` on `unicert-web`/`worker`, isolated allowed `systemctl`/`smartctl` probes behind `/run/unicert-ops/control.sock` (`unicert-ops.socket` / `unicert_ops_helper.py`), and required `has_recent_reauth` across all `AdminServerControlView` actions.
3. **Supply Chain, Bloat Removal & Django 5.2 LTS Upgrade (`VULN-DEP-01..04`):** Downgraded `PyMuPDF` to `1.28.2` (removing `onnxruntime 1.32.0` + 8 AI/layout packages), upgraded to **`Django 5.2.20 LTS`**, `djangorestframework 3.18.3`, and `pip 26.3.1`, locked 34 packages with SHA-256 hashes in [backend/requirements.lock](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/backend/requirements.lock), and added CI `pip-audit` + `npm audit` gates.
4. **DPDP Notice Infrastructure, Legacy Migration & Excel Privacy Guard (`VULN-PRV-01`, `VULN-PRV-02`, `VULN-PRV-04`, `VULN-CRY-02`):** Added blank-default `PortalConfiguration` notice/officer fields (migration `0005`), URL validation, `LoginPage` conditional footer, `migrate_legacy_attachments [--dry-run]`, `chrony-certin.conf.example`, `rotate 180` logrotate/journald configs, `_is_sensitive_custom_column()`, and per-role custom column visibility toggles.
5. **Cleaned Obsolete Deployment Files & Authored Verification Runbooks (`VULN-CFG-04`, `VULN-CFG-05`):** Removed legacy root `deploy/` scripts (`nginx_laptop_https.conf`, `nginx_tls_waf.conf`, `setup_laptop_ubuntu.sh`), fixed [deploy/cloudflared-config.yml.example](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/deploy/cloudflared-config.yml.example), and documented both live verification ([LIVE_DEPLOYMENT_VERIFICATION.md](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/docs/LIVE_DEPLOYMENT_VERIFICATION.md)) and Toshiba PostgreSQL/systemd staging verification ([TOSHIBA_STAGING_VERIFICATION.md](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/docs/TOSHIBA_STAGING_VERIFICATION.md)).

---

## 3. Readiness & Verification Classification (Live-First Policy)

### A. Live Deployment Verified (`2026-12-22`, Read-Only Unauthenticated Surface Only)
- Edge HTTP->`301` HTTPS redirect, TLSv1.3 cipher (`TLS_AES_256_GCM_SHA384`), unauthenticated `/student`, `/faculty`, `/admin` (`HTTP 200`, `0` JS errors, `0` `.map` files, mobile `390x844` layout, password-free Student login UI & portal footer isolation), dotfile/storage Nginx `404` blocks (`/.env`, `/.git/HEAD`, `/private_storage/`), unauthenticated API `403`/`404` JSON responses, and Cloudflare edge rejection of spoofed `CF-Connecting-IP`.

### B. Live Deployment `BLOCKED` (Primary Target — Cannot Certify Secure Yet)
- **Live Authenticated End-to-End Workflows & Live Patch Verification:** Blocked until explicit user approval is given to:
  1. Deploy the hardened working tree over live `de10470` (which currently exhibits `VULN-AUTH-BUG-01`, `VULN-CFG-01`, `VULN-SEC-11`, `VULN-CFG-02/03`, `VULN-DEP-01..04`, `VULN-CRY-02`, and `VULN-PRV-01..04`), and
  2. Provision isolated `SYNTH_QA_*` synthetic accounts/records and execute the controlled live verification plan in [docs/LIVE_DEPLOYMENT_VERIFICATION.md](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/docs/LIVE_DEPLOYMENT_VERIFICATION.md).

### C. Supplementary Local Evidence Only (Development Workspace)
Validated locally against SQLite (`config.settings.testing`) & ephemeral Chromium (**not substitute proof for live deployment**):
- `pytest -v --tb=short` (`63 passed in 40.03s`), `makemigrations --check` (`0`), `check` (`0`), `check --deploy` (`0`), `tsc --noEmit` (`0`), `vite build` (`2.10s`, `0` `.map`, `0` `window.prompt`), `npm audit --omit=dev` (`0`), `pip_audit` (`0` unexpected, `CVE-2026-137940` ignored), `SECRET_SCAN_HITS=0`, plus local isolated Chromium workflows (`cfba0eac-e084-48a4-bf03-bcd8e7619d38`).

### D. Blocked by Unresolved Technical / Dependency Monitors
- Production-gating `pillow 13.0.0` (`CVE-2026-137940`, TIFF `ImageMath` `mode="I"`, PyPI `13.1.0` not yet released; unreachable in CMS, tracked in CI with `--ignore-vuln CVE-2026-137940`).

### E. Requires Institutional Decision
1. **`PyMuPDF` AGPL-3.0 vs Artifex Commercial License (`VULN-DEP-02`).**
2. **DPDP Act 2023 / Rules 2025 Legal Decisions (`VULN-PRV-01`, pre-May 13, 2027):** Institutional Privacy Notice copy, Grievance Officer contacts, Sec. 6/7 lawful basis, Sec. 9 `< 18` minor workflow/exemption, retention schedules.
3. **CERT-In Operational SOP (`VULN-PRV-02`):** Designated PoC & 6-hour escalation playbook.
4. **Production Hosting, KMS/Vault & Off-Host Encrypted Backups (`VULN-CRY-01`, `VULN-PRV-03`):** Dedicated university production domain/hosting beyond ephemeral `trycloudflare.com` + external key custody & backup target.

### F. Accepted Design Risk
- **`VULN-AUTH-DESIGN-01` — Password-Free Student Login (Registration Number + Full Name Only):** Unchanged per non-negotiable requirement; compensated via rate limits, uniform `401`, hidden sensitive master columns, student-to-student IDOR enforcement, and strict portal separation.

---

## 4. Complete Deliverables Index

1. **Live Verification Report & Controlled Live Plan:** [docs/LIVE_DEPLOYMENT_VERIFICATION.md](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/docs/LIVE_DEPLOYMENT_VERIFICATION.md) *(primary live target reference)*
2. **Main Audit & Readiness Report:** [docs/SECURITY_AUDIT_REPORT.md](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/docs/SECURITY_AUDIT_REPORT.md) *(this document)*
3. **Vulnerability & Finding Register:** [docs/VULNERABILITY_REGISTER.md](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/docs/VULNERABILITY_REGISTER.md)
4. **Remediation Log & Complete File Diff Inventory:** [docs/SECURITY_REMEDIATION_LOG.md](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/docs/SECURITY_REMEDIATION_LOG.md)
5. **Local Automated & Supplementary Browser E2E Results:** [docs/SECURITY_TEST_RESULTS.md](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/docs/SECURITY_TEST_RESULTS.md)
6. **Origin PostgreSQL & Linux Staging Verification Runbook:** [docs/TOSHIBA_STAGING_VERIFICATION.md](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/docs/TOSHIBA_STAGING_VERIFICATION.md)
7. **Third-Party Dependency & Supply-Chain Audit:** [docs/THIRD_PARTY_DEPENDENCY_AUDIT.md](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/docs/THIRD_PARTY_DEPENDENCY_AUDIT.md)
8. **Institutional Decision & Operational Compliance Runbook:** [docs/PRIVACY_AND_OPERATIONS_COMPLIANCE.md](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/docs/PRIVACY_AND_OPERATIONS_COMPLIANCE.md)
9. **DPDP & CERT-In Privacy Baseline Audit:** [docs/PRIVACY_AUDIT_REPORT.md](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/docs/PRIVACY_AUDIT_REPORT.md)
10. **Security Configuration & Infrastructure Review:** [docs/SECURITY_CONFIGURATION_REVIEW.md](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/docs/SECURITY_CONFIGURATION_REVIEW.md)
11. **End-to-End Personal Data Flow Inventory:** [docs/DATA_FLOW_AND_PRIVACY_INVENTORY.md](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/docs/DATA_FLOW_AND_PRIVACY_INVENTORY.md)
12. **AI/LLM Audit (`N/A` Determination):** [docs/AI_SECURITY_AUDIT.md](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/docs/AI_SECURITY_AUDIT.md)
13. **Deployment Index & Architecture Docs:** [deploy/README.md](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/deploy/README.md), [docs/SECURITY.md](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/docs/SECURITY.md)
