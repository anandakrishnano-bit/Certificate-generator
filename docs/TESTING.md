# U-CERT Testing & Quality Assurance

## 1. Automated Backend Tests (`pytest`)
Run from `backend/`:
```powershell
..\.venv\Scripts\python.exe -m pytest -v
```
Linux/macOS:
```bash
../.venv/bin/python -m pytest -v
```

### Test Suites
- `backend/tests/test_pdf_fitting_and_preview.py`: Live preview PNG generation and overflow detection.
- `backend/tests/test_portal_e2e_and_security.py`: RBAC/IDOR blocking, TOTP MFA, login lockout, dynamic Excel fields, genuine PDF pipeline.
- `backend/tests/test_zero_trust_security.py`: Key rotation, tamper-evident audit hash chain, re-authentication, backup codes, session revocation, CIDR isolation, SQLi/XSS safety, background job queue, S3 health check.
- `backend/tests/test_verification_connector_and_auth.py`: 7-section side-by-side verification viewer, mismatch flagging, 520-row local Excel index, 500-student batch verification, HMAC replay protection, offline connector approval blocking, admin-approved faculty password reset, soft/permanent account deletion, and password-free student login.
- `backend/tests/test_admin_approval_authority.py`: Faculty-then-admin approval, direct admin approval enabled/disabled, admin approval disabled, duplicate generation blocking (`409`), unauthorized faculty generation blocking (`403`), and certificate revocation blocking student download (`403`).
- `backend/tests/test_separate_portals.py`: Portal context detection, host-only cookies, and cross-portal session/API isolation.

## 2. Frontend Build Verification
Run from `frontend/`:
```powershell
npm run build
```
Verifies TypeScript compilation (`tsc`) and Vite code-split production bundling (`StudentPortal`, `FacultyPortal`, `AdminPortal`).

## 3. Pre-Merge Checklist
1. `pytest -v` passes with 0 failures.
2. `npm run build` succeeds with 0 TypeScript errors.
3. No `.env`, `.key`, `.sqlite3`, or personal student data staged in `git status`.
4. All new endpoints enforce role/permission checks on the backend.
