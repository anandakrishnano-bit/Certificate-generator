# U-CERT Database Design & Concurrency

## Core Relational Entities
- **`accounts.User`**: Custom user (`STUDENT`, `FACULTY`, `ADMIN`), `registration_number`, `department`, `failed_login_attempts`, `locked_until`, `mfa_enabled`, `is_suspended`.
- **`accounts.FacultyPermission`**: Per-faculty capabilities (`can_view_requests`, `can_approve`, `can_reject`, `can_request_info`, `can_edit_student_info`, `can_generate_certificates`) and scopes (`allowed_certificate_type_ids`, `allowed_event_ids`, `allowed_departments`).
- **`accounts.UserSession`**, **`StudentLoginChallenge`**, **`StudentActivationCode`**, **`PasswordResetRequest`**, **`PasswordResetToken`**: Session revocation tracking and single-use hashed OTP/reset tokens.
- **`masterdata.MasterWorkbook`**, **`FieldCategory`**, **`CertificateField`**, **`StudentMasterRecord`**, **`FieldConfigHistory`**: Encrypted master workbook metadata, dynamic field schema, and authoritative student records (`batch_label`, `graduation_year`, `is_archived`, `archived_at`, `archived_by`, `archive_reason`).
- **`masterdata.MasterDataRetentionPolicy`**, **`PortalConfiguration`**: Configurable institutional retention years, archive-before-delete / dependency-protection flags, and DB-driven institution/numbering defaults (no hardcoded institution prefix).
- **`certificates.CertificateTemplate`**, **`Event`**, **`CertificateType`**, **`QuestionDefinition`**: Template placeholder metadata, workflow rules (`require_faculty_approval`, `require_admin_approval`, `faculty_can_generate`), and serial numbering config.
- **`certificates.CertificateRequest`**: Workflow state machine (`status`), `version` (optimistic concurrency), `answers_json`, `approval_history_json`, indexed on `(status, submitted_at)`, `(student, status)`, and `(certificate_type, status)`.
- **`certificates.IssuedCertificate`**, **`RequestAttachment`**: One-to-one issued certificate with unique `certificate_number`, `serial_number`, and encrypted storage key.
- **`certificates.BackgroundJob`**, **`WorkerHeartbeat`**: Persistent job queue (`QUEUED`, `PROCESSING`, `COMPLETED`, `FAILED`, `RETRYING`, `CANCELLED`), `idempotency_key`, `attempts`, `heartbeat_at`, indexed on `(status, next_retry_at)`.
- **`audit.AuditLog`**, **`audit.Notification`**: Immutable SHA-256 hash-chained audit trail (`sequence_num`, `prev_hash`, `entry_hash`).

## Locking & Transaction Rules
- **Short Transactions:** PDF rendering (`render_template_pdf_bytes`) executes outside DB transactions. Only serial reservation (`CertificateType` `select_for_update()`) and final `IssuedCertificate` persistence hold brief row locks.
- **State Transitions:** `FacultyRequestDecisionView` and `AdminRequestDecisionView` acquire `select_for_update()` on `CertificateRequest`, validate `version` and mutable statuses, and commit decision + `AuditLog` atomically.
- **Connection Management:** `production.py` sets `CONN_MAX_AGE = 60`, `CONN_HEALTH_CHECKS = True`, SSL enforcement (`DB_SSLMODE`), and optional `DB_STATEMENT_TIMEOUT_MS`.
