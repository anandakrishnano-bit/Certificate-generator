# CMS Privacy & Operational Compliance Checklist

**Date:** 2026-12-22  
**Baselines Referenced:** India DPDP Act 2023 & DPDP Rules 2025; CERT-In Directions (28 April 2022).  
**Important:** Engineering controls alone do not create legal compliance. Institutional legal, Data Protection Officer (DPO), and CERT-In Point of Contact decisions below are explicitly flagged where human institutional approval is mandatory.

---

## 1. DPDP Act 2023 & DPDP Rules 2025 Readiness Checklist

| Item | Engineering Status in CMS | Institutional Decision / Action Required |
| --- | --- | --- |
| **Configurable Privacy Notice (Sec. 5; Rule 3 — Effective 13 May 2027)** | **Implemented (Blank at Startup):** `PortalConfiguration` supports `privacy_notice_text`, `privacy_notice_url` (`https://`, `http://`, or `/` validated), `grievance_officer_name`, `grievance_officer_contact`, and `minor_consent_note`. Configured via **Admin Portal -> Retention & Institution Settings** and rendered concisely on `LoginPage` only when non-empty. | **Institution Legal/DPO Decision:** Draft official institutional privacy policy URL, purpose statement, and retention summary prior to May 2027. Never hardcode generic policy copy. |
| **Under-18 / Minor Applicants (Sec. 9; Rule 10 — Effective 13 May 2027)** | **Configuration Slot Added (`minor_consent_note`):** CMS imports institutional student records from Master Workbooks (`StudentMasterRecord`) without guessing student age or parental consent. | **Institution Legal/DPO Decision:** Confirm whether students under 18 (e.g., first-year UG/diploma cohorts) are covered by an institutional statutory/Rule exemption or require verifiable parent/guardian consent workflow outside or before enrollment. |
| **Grievance Officer Contact Point (Sec. 13)** | **Configurable Contact Fields Ready:** `grievance_officer_name` and `grievance_officer_contact`. | **Institution Decision:** Appoint a designated Grievance Redressal Officer and populate real contact details before production launch. |
| **Data Minimization & Role Scoping (Sec. 8)** | **Enforced Technically:** Newly discovered Excel columns default hidden (`visible_to_student=False`, `visible_to_faculty=False`); student profiles strip hidden columns & internal `source_column` metadata; Faculty see only `allowed_view_field_keys`. | **Operational Governance:** Master Excel uploaders must exclude irrelevant sensitive columns (Aadhaar/financial/health fields) not needed for certificates. |
| **Retention & Erasure (Sec. 8(7); Rule 8)** | **Implemented (`MasterDataRetentionPolicy`):** Configurable `retention_years` (default `5`), dependency guards blocking deletion of records tied to pending requests or issued certificates, dry-run lifecycle CLI & UI, retryable storage purge (`storage_delete` background jobs), and selective `wipe-all` preserving management accounts. | **Institution Governance:** Approve official retention duration (`retention_years`) matching university academic/degree statutes before running permanent purges. |

---

## 2. CERT-In Directions (28 April 2022) & Security Operations Checklist

| Requirement | Technical Control Implemented | Operator Action Required on Host |
| --- | --- | --- |
| **180-Day ICT Log Retention in India** | Updated [deploy/logrotate-unicert](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/deploy/logrotate-unicert) (`rotate 180`), added [deploy/home_server/logrotate-unicert-nginx](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/deploy/home_server/logrotate-unicert-nginx) (`rotate 180`), and updated [setup_home_server.sh](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/deploy/home_server/setup_home_server.sh) journald retention to `MaxRetentionSec=180day` (`400M` cap) alongside immutable Postgres `AuditLog` hash chains. | Verify `/var/log/unicert/`, `/var/log/nginx/`, and disk capacity quarterly on Toshiba (`df -h /var/log`) and export compressed archived logs off-host if HDD approaches capacity. |
| **NIC / NPL Time Synchronization (`Asia/Kolkata`)** | Created [chrony-certin.conf.example](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/deploy/home_server/chrony-certin.conf.example) pinned to `ntp.nic.in` and `time.nplindia.org`; integrated into `setup_home_server.sh`. Django enforces `TIME_ZONE = "Asia/Kolkata"`, `USE_TZ = True`. | On Toshiba staging deploy, verify synchronization with `chronyc sources -v` and `timedatectl status`. |
| **6-Hour Incident Reporting & Designated PoC** | `SystemIncident` table, `X-Correlation-ID` headers, and SHA-256 tamper-evident `AuditLog` capture incident telemetry without logging PII or secrets (`redact_log_text`). | **Institutional Operational SOP Required:** Designate an institutional CERT-In Point of Contact (PoC), maintain offline emergency contact list, and follow the 6-hour escalation procedure in Section 3. |

### 6-Hour Security Incident Response Runbook (Template Checklist)
1. **Hour 0–1 (Contain & Preserve):** Disable public exposure immediately (`sudo ucert-ctl tunnel-stop`), inspect `SystemIncident` & `/api/admin/audit-logs/verify/` hash chain, capture read-only logs (`journalctl`, `/var/log/nginx/`, `/var/log/unicert/`), do **not** wipe logs or reboot prior to log preservation.
2. **Hour 1–4 (Assess Scope):** Determine affected records/roles (`UserSession`, `AuditLog` actor IPs, recent `IssuedCertificate`/attachment accesses), revoke compromised sessions/tokens (`RevokeOtherSessionsView` / password resets / key rotation `AdminRotateKeysView` after containment).
3. **Hour 4–6 (Report):** Designated Institutional PoC notifies university ISO/CISO, CERT-In (within **6 hours** for reportable cybersecurity incidents), and prepares DPDP Data Protection Board / Data Principal notifications if personal data breach is confirmed.

---

## 3. Legacy Plaintext Attachment Migration & Encrypted Off-Host Backups

1. **Migrate Any Pre-Audit Plaintext `.bin` Attachments:**
   ```bash
   # Preview legacy plaintext attachments safely without changing files:
   sudo -u unicert bash -c 'set -a; . /etc/unicert/unicert.env; set +a; DJANGO_SETTINGS_MODULE=config.settings.production /opt/unicert/.venv/bin/python /opt/unicert/backend/manage.py migrate_legacy_attachments --dry-run'

   # Execute AES-256-GCM in-place encryption (verifies SHA-256 round-trip before removing old .bin):
   sudo -u unicert bash -c 'set -a; . /etc/unicert/unicert.env; set +a; DJANGO_SETTINGS_MODULE=config.settings.production /opt/unicert/.venv/bin/python /opt/unicert/backend/manage.py migrate_legacy_attachments'
   ```
2. **Off-Host Encrypted Backup Replication (`unicert-backup.service`):**
   - Daily `unicert-backup.timer` generates AES-256-GCM encrypted `.ucbak` archives containing PostgreSQL dumps + private files (`backups/` excluded recursively) verified by SHA-256 manifest.
   - Single-disk backups on Toshiba HDD do **not** survive disk failure: configure **either** encrypted external USB copy, Lenovo SSH `scp` pulls (see [DEPLOYMENT_AND_BACKUP.md](file:///c:/Users/anand/Downloads/Antigravity%20Projects/UniCertPortal/docs/DEPLOYMENT_AND_BACKUP.md)), or `rclone` remote sync while storing encryption keys (`/etc/unicert/unicert.env`) separately from `.ucbak` archives.
