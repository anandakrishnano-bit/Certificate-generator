# U-CERT Security Architecture

For the original OWASP ASVS 5.0 threat model, see [THREAT_MODEL_AND_SECURITY.md](THREAT_MODEL_AND_SECURITY.md).

## Key Security Controls
1. **Authentication & Password Storage:**
   - Faculty & Administrators authenticate with Argon2id-hashed passwords (`PASSWORD_HASHERS = ["django.contrib.auth.hashers.Argon2PasswordHasher"]`), progressive account lockout (`LOGIN_MAX_FAILURES = 5`, `LOGIN_LOCKOUT_SECONDS = 300`), and TOTP MFA + Argon2-hashed single-use backup codes.
   - Students use password-free institutional verification (`Register Number` + `Full Name` matched against official records, followed by a single-use 6-digit OTP or Admin-issued activation code).
   - Faculty password resets require explicit Administrator approval (`PasswordResetRequest`), issue a SHA-256-hashed single-use token, revoke all active `UserSession`s, and preserve MFA.

2. **Portal & Session Isolation:**
   - Host-only cookies (`SESSION_COOKIE_DOMAIN = None`, `CSRF_COOKIE_DOMAIN = None`) prevent session reuse across `student.*`, `faculty.*`, and `admin.*`.
   - `SecurityHeadersAndSessionMiddleware` enforces host-to-role matching, blocks cross-portal API routes, checks `UserSession.is_revoked`, and applies `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Content-Security-Policy`, and `Cache-Control: no-store` on `/api/`.

3. **Master Excel Privacy & Local Connector:**
   - Master workbooks uploaded to cloud storage are encrypted at rest with AES-256-GCM envelope encryption (`apps/accounts/crypto_utils.py`).
   - When using the **Local Data Connector** (`local_connector/server.py`), the master workbook never leaves the administrator's computer; requests are signed with HMAC-SHA256 (`X-Device-Id`, `X-Timestamp`, `X-Nonce`, `X-Signature`), expire after 60 seconds, reject replayed nonces, and enforce `max_batch_size` and `allowed_fields`.
   - Faculty and students can never download the complete master workbook (`ExportMasterRecordsView` returns `403` for non-Admins).

4. **Tamper-Evident Audit Logging:**
   - `AuditLog` entries are append-only (`save()`/`delete()` raise `PermissionError` on modification) and linked by a SHA-256 hash chain verifiable via `/api/admin/audit-logs/verify/`.
