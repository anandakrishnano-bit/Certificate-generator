# Security Policy — CMS (Certificate Management System)

## Supported Versions
Active development and security fixes are applied to the `main` branch.

## Reporting a Vulnerability
Do **not** open a public GitHub issue for security vulnerabilities, exposed credentials, or privacy flaws.

Report security issues privately to the repository maintainer via GitHub Security Advisories (if enabled on the repository) or direct maintainer contact, including:
- Affected portal or endpoint (`/student`, `/faculty`, `/admin`, `/api/...`, or `local_connector/`)
- Steps to reproduce using dummy data only
- Potential impact on authentication, authorization, or master Excel privacy

## Security Principles
- Host-only session/CSRF cookies (`SESSION_COOKIE_DOMAIN = None`) across the three separate portals.
- Argon2id password hashing, TOTP MFA + single-use backup codes, and progressive lockout.
- AES-256-GCM envelope encryption for stored workbooks, templates, and issued certificates.
- Tamper-evident SHA-256 hash-chained `AuditLog` entries.
