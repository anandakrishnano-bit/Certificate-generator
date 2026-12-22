# Threat Model, OWASP ASVS 5.0 Baseline & Security Verification

## 1. Security Verification Baseline
CMS (Certificate Management System) targets **OWASP ASVS 5.0** Level 2 controls appropriate for institutional academic records:

- **Authentication (V2):**
  - Argon2id password hashing (`django.contrib.auth.hashers.Argon2PasswordHasher`).
  - Optional TOTP Multi-Factor Authentication (`pyotp`) for Faculty and Administrator accounts with AES-256-GCM encrypted secrets.
  - Progressive account lockout (`LOGIN_MAX_FAILURES = 10` consecutive errors, 300s lockout) and IP-window rate limiting.
  - Uniform generic login and password-reset responses preventing credential enumeration.
  - Session key rotation (`django.contrib.auth.login` -> `cycle_key()`) on login and password change; `HttpOnly`, `SameSite=Lax`, `Secure` (production) cookies.
- **Access Control (V4):**
  - Server-side RBAC (`IsAdminRole`, `IsFacultyOrAdmin`, `IsStudentRole`) and granular `FacultyPermission` enforcement on every API endpoint.
  - Strict student ownership checks on `CertificateRequest` and `IssuedCertificate` downloads.
  - Role-based visibility flags on `CertificateField` (`visible_to_student`, `visible_to_faculty`, `exportable`) so sensitive newly discovered Excel columns (secret/internal/remark/government-ID/income/medical/disciplinary keywords) default hidden (`False`) and every field can be toggled per role in the Admin Certificate Fields Registry.
- **Data Protection & File Security (V6, V12):**
  - Master Excel workbooks and issued PDF certificates are encrypted at rest with **AES-256-GCM envelope encryption** using a server-side Key Encryption Key (`MASTER_KEY_ENCRYPTION_KEY_B64`) stored outside the codebase.
  - Uploaded Excel files are decrypted strictly in RAM (`io.BytesIO`) with `openpyxl(..., read_only=True, data_only=True)` — VBA macros are never executed.
  - Uploaded files are validated by binary magic bytes (`%PDF-`, `PK\x03\x04`, PNG/JPG) and size/page limits, and stored under random UUID filenames outside public static directories.
- **Web Hardening & Auditability (V7, V14):**
  - Django CSRF middleware, strict `Content-Security-Policy`, `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Cache-Control: no-store` on `/api/`.
  - Immutable append-only `AuditLog` recording authentication, permission changes, approvals, rejections, PDF generation, downloads, and Excel imports/exports without logging passwords or keys.

## 2. Residual Risks & Operational Assumptions
- **No system is unbreakable:** Security depends on proper host OS hardening, TLS termination (HTTPS), strong `MASTER_KEY_ENCRYPTION_KEY_B64` rotation/KMS protection, and timely OS/dependency patching.
- **Email & Malware Scanning:** Production deployments should wire `ForgotPasswordRequestView` to institutional SMTP/TLS and optionally integrate ClamAV/ICAP scanning on upload endpoints.
