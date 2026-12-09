# Changelog — U-CERT

All notable changes to **U-CERT (University Certificate Management System)** are documented here based on the repository's actual commit history.

## [Unreleased] — 2026-12-09
### Added
- **Side-by-Side Record Verification Viewer** (`apps/certificates/verification_engine.py`, `FacultyPortal.tsx`) comparing student answers against official database fields with explicit mapping, formatting normalization, and mismatch flagging.
- **Secure Local Excel Data Connector** (`local_connector/index_engine.py`, `local_connector/server.py`, `apps/masterdata/connector_service.py`) with local SQLite indexing for large datasets (500+ rows), HMAC-SHA256 device authentication, 60s request expiration, nonce replay protection, and per-field RBAC.
- **Administrator Certificate Approval & Issuance Authority** (`AdminRequestListView`, `AdminRequestDecisionView`, `AdminGenerateCertificateView`, `AdminBatchGenerateView`, `AdminRevokeCertificateView`) with per-certificate-type workflow toggles, duplicate-generation prevention (`409 Conflict`), controlled reissue, and revocation.
- **Separate Student, Faculty, and Administrator Portals** with host-only cookies, `SecurityHeadersAndSessionMiddleware` cross-portal isolation, `PortalContextView`, code-split React lazy bundles, and Nginx multi-host TLS configuration (`deploy/nginx_tls_waf.conf`).
- **Authentication & Account Management Improvements**:
  - Administrator-approved faculty password-reset workflow (`PasswordResetRequest`).
  - Password-free student login (`StudentLoginInitiateView`, `StudentLoginVerifyView`) with Register Number + Full Name + 6-digit OTP / Admin activation code.
  - Soft/permanent account deletion safeguards, restoration, and account history.
  - Institutional loading indicators (`SisLoader.tsx`).
- **Project-Wide Rebranding** to **U-CERT — University Certificate Management System**.

### Fixed
- Fixed GitHub Actions `secrets` expression in `.github/workflows/ci_deploy.yml`.
- Fixed portal footer links on `.onrender.com` and added template re-upload/delete recovery for ephemeral container restarts.
- Fixed silent error swallowing, missing double-submit guards, and session-expiry handling in `StudentPortal.tsx` and `api/client.ts`.

## Historical Commits
- `2dc54a4` — Fix portal footer links on onrender.com and add template re-upload/delete recovery
- `5a22048` — Fix GitHub Actions secrets expression in ci_deploy.yml
- `a68b35e` — Implement U-CERT rebranding, verification viewer, local connector, admin approval authority, and separate portals
- `2e6cde5` — Wire Neon PostgreSQL, upgrade PDF text fitting & live preview, fix responsive UI
- `b06eba9` — Add bootstrap_admin, Faculty job progress/edit, Admin question & numbering UI, PWA registration
- `2b29b9d` — Initial commit
