# U-CERT Quality, Security & UX Audit Report

**Audit Date:** 2026-12-09  
**Scope:** Student Portal, Faculty Portal, Administrator Portal, Local Excel Connector, Backend APIs, PDF/Excel Engines, and Responsive CSS.

---

## 1. Issues Discovered & Fixed

| ID | Portal / Area | Component / Workflow | Severity | Description & Root Cause | Fix Applied | Test & Result |
|---|---|---|---|---|---|---|
| `QA-001` | Faculty & Admin / Backend | Supporting Attachments (`StudentAttachmentUploadView`, `FacultyPortal.tsx`, `AdminPortal.tsx`) | **High** | Students could upload documents, but no download endpoint existed, and files were written only to local disk (`PRIVATE_STORAGE_ROOT/attachments/`) instead of `private_storage` (S3/R2). | Updated `StudentAttachmentUploadView` to use `private_storage.put_bytes`; added `AttachmentDownloadView` (`/api/attachments/<id>/download/`) with Student ownership / Faculty `can_view_requests` / Admin RBAC + `nosniff`; added download links in Faculty & Admin UI. | `test_attachment_upload_download_rbac_and_template_recovery` — **PASSED** |
| `QA-002` | Admin / Backend | `TemplatePreviewView` (`certificates/views.py`) | **High** | Missing template PDF on ephemeral storage caused an unhandled `FileNotFoundError` (`500 Internal Server Error`) instead of a clean `404` recovery message. | Wrapped `render_template_preview_png` in `try/except FileNotFoundError` returning `404` with instructions to re-upload; added `file_available`, `POST` replace, and `DELETE` on `TemplateDetailView`. | `test_attachment_upload_download_rbac_and_template_recovery` — **PASSED** |
| `QA-003` | Admin / Frontend | `AdminPortal.tsx` (`toggleFieldBool`, `toggleFacultyPerm`, Question Builder) | **High** | Several `apiRequest` mutations lacked `try/catch` (silently failing on errors), and the Question Builder lacked `mapped_field_key`, `requires_human_judgment`, and `is_additional_info` inputs. | Added `try/catch` error reporting via `setErr` and added DB field mapping + human review + additional info controls to Question Builder. | `npm run build` (`tsc && vite build`) — **PASSED** |
| `QA-004` | Faculty / Frontend | `FacultyPortal.tsx` (`Approved & Generation` tab) | **Medium** | `ADMIN_APPROVED` requests were omitted from the `Approved & Generation` filter and batch-select checkboxes. | Included `ADMIN_APPROVED` in filter and checkbox conditions (respecting `faculty_can_generate !== false`). | `npm run build` — **PASSED** |
| `QA-005` | Student / Frontend | `StudentPortal.tsx` (`handleSubmitRequest`, `loadAll`, `account` tab) | **Medium** | Invalid/oversized attachments were only rejected *after* creating the `CertificateRequest` on the backend; `loadAll` swallowed errors silently; `account` tab showed a broken Change Password form for password-free student accounts. | Pre-validated file extension & 5 MB size before creating request; added `pageErr`, `submitting` double-submit guard, `try/catch` on `sessionStorage`, and replaced Change Password with Account & Notices. | `npm run build` — **PASSED** |
| `QA-006` | All Portals / Frontend | `api/client.ts`, `App.tsx`, `LoginPage.tsx`, `sis-kare.css` | **Medium** | Network offline threw raw `TypeError`, expired `401` sessions did not reset UI to login, portal footer links pointed to `yourdomain.com` on `.onrender.com`, and `:focus-visible` / mobile rules were missing. | Added friendly network error message, `unicert:session-expired` listener, `.onrender.com` path-routing in footer links, `:focus-visible` outlines, and `@media (max-width: 767px)` responsive rules. | `npm run build` — **PASSED** |
| `QA-007` | Admin / Backend | `AdminGenerateCertificateView` (`certificates/views.py`) | **Medium** | Checking request status before checking `existing` `IssuedCertificate` returned `400` instead of `409 Conflict` on duplicate generation. | Reordered duplicate-issuance check before status check. | `test_admin_approval_workflow_issuance_revocation_and_guards` — **PASSED** |

---

## 2. Coverage Summary
- **Backend Automated Suites (`pytest -v`):** 16 / 16 tests passed (covering RBAC/IDOR, TOTP MFA, lockout, key rotation, audit hash chain, SQLi/XSS, S3 health check, side-by-side verification viewer, 520-row local Excel index & 500-student batch, offline connector blocking, admin-approved password reset, soft/permanent deletion, password-free student login, separate portal hosts, admin approval authority, and attachment RBAC + template recovery).
- **Frontend Production Build (`npm run build`):** TypeScript check + Vite code-split build succeeded (`1.73s`, 0 errors).
- **Areas Not Executed in This Audit:**
  - Interactive live browser clicking across desktop/tablet/mobile viewports (500+ px to 360 px) was not automated with Playwright; responsive CSS and code-split builds were verified via source inspection and `tsc && vite build`.
  - Live email delivery via external SMTP (`EMAIL_HOST`) and live S3/R2 bucket writes were not tested against external production credentials.

---

## 3. Live Render Webpage Inspection (`https://sis-kare-unicert-portal.onrender.com`)
Inspected interactively in a live browser (`1110×746` viewport) across `/admin` (all 8 tabs), `/faculty`, and `/student`:
- **Verified Working Live:** U-CERT branding, tab titles, sidebar navigation, Certificate Approvals (`REQ-2026-00001` inspection + side-by-side DB table + Approval History), Audit Logs (`Verify Audit Hash Chain` -> 83 entries intact), Role Isolation (`Access Denied` when ADMIN visits `/faculty` or `/student`), and signed-out `/student` and `/faculty` login screens + footer links.
- **Additional Live Findings Fixed Locally:**
  - `QA-008` (High): Clicking `Render Live PDF Preview` on a missing template returned HTTP `500` on the live site (prior to pushing `QA-002`) and threw an uncaught promise rejection in `AdminPortal.tsx`. Added `try/except` in `AdminPortal.tsx` preview & save formatting buttons.
  - `QA-009` (Low/Medium): `DataTable` `Show 10 entries` `<select>` was too narrow (`72px`), template formatting number inputs clipped values, and `table-responsive` wrapper was missing on the placeholder formatting table. Fixed widths (`84px` / `minWidth: 64px`) and added `table-responsive`.
  - `QA-010` (Low): `Access Denied` screen in `App.tsx` lacked the U-CERT header bar. Added the U-CERT header to the Access Denied screen.
