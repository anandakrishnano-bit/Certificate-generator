# U-CERT Database Schema & Models

U-CERT uses Django ORM (`backend/apps/*/models.py`) with PostgreSQL in production (`config/settings/production.py`) and SQLite in local development/testing.

## Entity-Relationship Diagram

```mermaid
erDiagram
    User ||--o| FacultyPermission : "has (FACULTY)"
    User ||--o{ UserSession : "owns"
    User ||--o{ PasswordResetRequest : "requests"
    User ||--o{ PasswordResetToken : "receives"
    User ||--o{ TOTPBackupCode : "owns"
    User ||--o{ CertificateRequest : "submits"
    User ||--o{ Notification : "receives"

    Event ||--o{ CertificateType : "groups"
    CertificateTemplate ||--o{ CertificateType : "renders"
    CertificateType ||--o{ QuestionDefinition : "defines"
    CertificateType ||--o{ CertificateRequest : "requested_for"

    CertificateRequest ||--o{ RequestAttachment : "has"
    CertificateRequest ||--o| IssuedCertificate : "issues"

    FieldCategory ||--o{ CertificateField : "categorizes"
    MasterWorkbook ||--o{ CertificateField : "maps"
    MasterWorkbook ||--o{ StudentMasterRecord : "imports"
    CertificateField ||--o{ FieldConfigHistory : "audits"
```

## Core Models by App

### 1. `apps.accounts` (`backend/apps/accounts/models.py`)
- **`User` (`AbstractUser`):** UUID primary key, `role` (`STUDENT`, `FACULTY`, `ADMIN`), `registration_number` (indexed), `full_name`, `department`, `mobile_number`, `is_suspended`, `must_change_password`, `mfa_enabled`, `mfa_secret_enc`, `failed_login_attempts`, `locked_until`, soft-delete fields (`is_deleted`, `deleted_at`, `deleted_by`).
- **`FacultyPermission`:** `OneToOneField(User)` with granular booleans (`can_view_requests`, `can_approve`, `can_reject`, `can_request_info`, `can_edit_student_info`, `can_generate_certificates`, `can_manage_templates`, `can_manage_questions`, `can_export_records`, `can_request_batch_verification`) and scope lists (`allowed_certificate_type_ids`, `allowed_event_ids`, `allowed_departments`, `allowed_batches`, `allowed_view_field_keys`, `max_batch_size`).
- **`PasswordResetRequest` & `PasswordResetToken`:** Admin-reviewed reset workflow (`PENDING`, `APPROVED`, `REJECTED`, `COMPLETED`) and SHA-256 hashed single-use expiring tokens.
- **`StudentLoginChallenge` & `StudentActivationCode`:** 6-digit hashed OTP challenges and admin-issued activation codes for password-free student login.
- **`UserSession` & `TOTPBackupCode`:** Active session tracking for revocation and Argon2-hashed MFA recovery codes.

### 2. `apps.certificates` (`backend/apps/certificates/models.py`)
- **`Event` & `CertificateTemplate`:** Institutional events and encrypted PDF templates (`storage_name`, `placeholders_json`, `page_width_pt`, `page_height_pt`, `is_outlined_or_image`).
- **`CertificateType`:** Links `Event` and `CertificateTemplate`, with `numbering_config_json`, `eligibility_rules_json`, `question_version`, and workflow flags (`require_faculty_approval`, `require_admin_approval`, `allow_direct_admin_approval`, `faculty_can_generate`).
- **`QuestionDefinition`:** Versioned questions (`yes_no`, `mcq`, `text`, `date`, `file_upload`), `conditional_rule_json`, `eligibility_rule_json`, `mapped_field_key`, `requires_human_judgment`, `is_additional_info`.
- **`CertificateRequest`:** `reference_number`, `status` (`SUBMITTED`, `UNDER_REVIEW`, `ADDITIONAL_INFO_REQUIRED`, `FACULTY_APPROVED`, `PENDING_ADMIN_APPROVAL`, `ADMIN_APPROVED`, `APPROVED`, `REJECTED`, `GENERATION_PENDING`, `ISSUED`, `REVOKED`), `answers_json`, `faculty_decision`, `admin_decision`, `approval_history_json`, `mismatch_flagged`, `mismatch_flag_reason`.
- **`IssuedCertificate`:** `OneToOneField(CertificateRequest)`, `certificate_number` (unique), `serial_number`, `storage_name` (`.pdf.enc`), `is_revoked`, `revoked_by`, `revoked_at`, `revocation_reason`.
- **`BackgroundJob`:** Tracks async batch PDF generation jobs.

### 3. `apps.masterdata` (`backend/apps/masterdata/models.py`)
- **`MasterWorkbook`:** Encrypted workbook metadata (`encrypted_storage_name`, `sha256_plaintext`, `detected_headers`, row stats).
- **`FieldCategory`, `CertificateField`, `FieldConfigHistory`:** Dynamic field registry with role visibility (`visible_to_student`, `visible_to_faculty`, `usable_in_certificate`, `exportable`).
- **`StudentMasterRecord`:** Operational student records indexed by `registration_number` and `(department, registration_number)`.
- **`LocalConnectorConfig`, `ConnectorDevice`, `RecordVerificationBatch`:** Local connector settings, HMAC device credentials, and bounded batch verification jobs.

### 4. `apps.audit` (`backend/apps/audit/models.py`)
- **`AuditLog`:** Append-only, immutable (`save()`/`delete()` blocked on existing rows), SHA-256 hash-chained (`sequence_num`, `prev_hash`, `entry_hash`).
- **`Notification`:** In-portal notifications for students and faculty.
