# U-CERT Certificate Approval & Generation Workflow

## End-to-End Lifecycle

```mermaid
flowchart TD
    S["Student Submits Request<br/>(SUBMITTED)"] --> F{"Faculty Review<br/>(if require_faculty_approval)"}
    F -->|Reject| R["REJECTED"]
    F -->|Request Info| AI["ADDITIONAL_INFO_REQUIRED"]
    AI -->|Student Resubmits| F
    F -->|Approve + Admin Required| PA["PENDING_ADMIN_APPROVAL"]
    F -->|Approve + Admin Not Required| AP["APPROVED"]
    PA -->|Admin Approves| AA["ADMIN_APPROVED"]
    PA -->|Admin Rejects| R
    PA -->|Return to Faculty| UR["UNDER_REVIEW"]
    S -->|Direct Admin Approval<br/>(if allow_direct_admin_approval)| AA
    AP --> GEN{"Generate PDF<br/>(Admin or Permitted Faculty)"}
    AA --> GEN
    GEN -->|Success| IS["ISSUED<br/>(Student Download Enabled)"]
    IS -->|Admin Revokes| REV["REVOKED<br/>(Download Blocked)"]
    REV -->|Controlled Reissue| IS
```

## Per-Certificate-Type Workflow Settings
Configured on `CertificateType` in **Administrator Portal → Certificate Types & Events**:
- `require_faculty_approval`: Whether faculty review is expected before admin approval.
- `require_admin_approval`: Whether faculty approval routes to `PENDING_ADMIN_APPROVAL` instead of `APPROVED`.
- `allow_direct_admin_approval`: Whether an administrator can approve a request directly without prior faculty approval.
- `faculty_can_generate`: Whether permitted faculty can generate PDFs for this certificate type (administrators always retain generation authority).

## PDF Generation & Template Recovery
- Templates are inspected with PyMuPDF (`inspect_and_store_template`), detecting `{{PLACEHOLDER}}` tokens and page dimensions, and stored encrypted.
- During generation (`generate_certificate_for_request`), placeholders are redacted cleanly, measured with ReportLab/fontTools, dynamically shrunk if needed to prevent overflow, and verified with `pikepdf` + `PyMuPDF` (zero remaining `{{...}}` tokens).
- Duplicate generation on an already-issued, non-revoked certificate returns `409 Conflict`. Corrections require **Revoke** or **Controlled Reissue** with a recorded reason.
- If a template PDF is missing from storage (for example when moving storage locations), **Administrator Portal → PDF Templates** displays `File Missing — Re-upload PDF` with in-place **Re-upload PDF** and **Delete** controls.
