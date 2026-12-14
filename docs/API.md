# U-CERT REST API Reference

All routes are defined in `backend/config/urls.py`. Authenticated endpoints use Django session cookies + `X-CSRFToken`.

## Health & Portal Context
| Method | Endpoint | Access | Purpose |
|---|---|---|---|
| `GET` | `/api/health/` | Public | DB, worker heartbeat, private storage, and disk readiness check |
| `GET` | `/api/events/pulse/` | Active Portal User | Role-scoped request/notification/job change versions for real-time tab sync |
| `GET` | `/api/portal/context/` | Public | Returns active portal (`STUDENT`/`FACULTY`/`ADMIN`) from host |
| `GET`/`PUT` | `/api/admin/portal-config/` | User (GET) / Admin (PUT) | DB-backed institutional name, prefix code, department code, and numbering pattern |

## Authentication & Account Security
| Method | Endpoint | Access | Purpose |
|---|---|---|---|
| `GET` | `/api/auth/csrf/` | Public | Issue CSRF cookie/token |
| `POST` | `/api/auth/login/` | Public | Faculty / Admin login (with TOTP MFA / backup code) |
| `POST` | `/api/auth/student/initiate/` | Public (Student host) | Verify Register Number + Full Name against active Master Data and sign in |
| `POST` | `/api/auth/student/verify/` | Public (Student host) | Legacy activation-code challenge verification |
| `POST` | `/api/auth/logout/` | Authenticated | End current session |
| `GET` | `/api/auth/me/` | Active Portal User | Current user profile & unread notification count |
| `POST` | `/api/auth/forgot-password/` | Public | Submit password reset request for Admin review |
| `POST` | `/api/auth/reset-password/` | Public | Complete reset using Admin-approved single-use token |
| `POST` | `/api/auth/mfa/setup/` | Faculty / Admin | Generate TOTP secret & provisioning URI |
| `POST` | `/api/auth/mfa/enable/` | Faculty / Admin | Verify TOTP code and enable MFA |
| `POST` | `/api/auth/mfa/backup-codes/` | Faculty / Admin | Generate 8 single-use backup codes |
| `POST` | `/api/auth/reauthenticate/` | Active Portal User | Explicit re-auth before sensitive operations |

## Student Portal
| Method | Endpoint | Access | Purpose |
|---|---|---|---|
| `GET` | `/api/student/profile/` | Student | Role-filtered student profile fields |
| `GET` | `/api/student/certificate-types/` | Student | Enabled certificate types for student's department |
| `GET` | `/api/student/certificate-types/<id>/questions/` | Student | Active questions for selected certificate type |
| `GET`/`POST` | `/api/student/requests/` | Student | List own requests / submit new request |
| `POST` | `/api/student/requests/<id>/resubmit/` | Student | Respond to additional-info request |
| `POST` | `/api/student/requests/<id>/attachments/` | Student | Upload PDF/PNG/JPG supporting document |
| `GET` | `/api/certificates/<cert_id>/download/` | Owner / Faculty / Admin | Download issued PDF (blocked if revoked or unissued) |

## Faculty Portal
| Method | Endpoint | Access | Purpose |
|---|---|---|---|
| `GET` | `/api/faculty/dashboard/` | Faculty / Admin | Request status counts |
| `GET` | `/api/faculty/requests/` | Faculty / Admin | Paginated requests filtered by permissions |
| `GET`/`PATCH` | `/api/faculty/requests/<id>/` | Faculty / Admin | Request detail + 7-section `verification_report` |
| `POST` | `/api/faculty/requests/<id>/decision/` | Faculty / Admin | `approve`, `reject`, `request_info`, `flag_mismatch`, `save_remarks` |
| `POST` | `/api/faculty/requests/<id>/generate/` | Faculty (permitted) / Admin | Generate single PDF (respects workflow & duplicate blocks) |
| `POST` | `/api/faculty/requests/batch-generate-job/` | Faculty (permitted) / Admin | Queue background batch PDF generation |
| `GET` | `/api/faculty/jobs/<job_id>/` | Creator / Admin | Poll batch job status |
| `GET`/`POST` | `/api/faculty/record-verifications/` | Faculty / Admin | Individual, group, or department official record lookup |
| `GET` | `/api/faculty/record-verifications/<batch_id>/` | Requester / Admin | Poll batch verification progress & paginated results |

## Administrator Portal
| Method | Endpoint | Access | Purpose |
|---|---|---|---|
| `GET` | `/api/admin/dashboard/` | Admin | System counts & recent audit activity |
| `GET`/`POST` | `/api/admin/certificate-requests/` | Admin | List all certificate requests (filterable by status) |
| `GET` | `/api/admin/certificate-requests/<id>/` | Admin | Inspect request, verification report & approval history |
| `POST` | `/api/admin/certificate-requests/<id>/decision/` | Admin | `approve`, `reject`, `request_info`, `return_to_faculty` |
| `POST` | `/api/admin/certificate-requests/<id>/generate/` | Admin | Generate or controlled `reissue` |
| `POST` | `/api/admin/certificate-requests/batch-generate/` | Admin | Batch generate approved certificates |
| `POST` | `/api/admin/certificates/<cert_id>/revoke/` | Admin | Revoke issued certificate with reason |
| `POST` | `/api/admin/jobs/<job_id>/cancel/` | Admin | Cancel queued/processing background job |
| `GET`/`POST` | `/api/admin/users/` | Admin | Search, paginate, and create accounts |
| `PATCH`/`DELETE` | `/api/admin/users/<id>/` | Admin | Edit, activate/suspend, soft/permanent delete |
| `POST` | `/api/admin/users/<id>/restore/` | Admin | Restore soft-deleted account |
| `GET` | `/api/admin/users/<id>/history/` | Admin | Account audit history |
| `PUT` | `/api/admin/users/<id>/permissions/` | Admin | Update granular `FacultyPermission` |
| `GET` | `/api/admin/password-reset-requests/` | Admin | List pending/reviewed faculty reset requests |
| `POST` | `/api/admin/password-reset-requests/<id>/decision/` | Admin | Approve (issue token) or reject reset request |
| `POST` | `/api/admin/student-activation-code/` | Admin | Issue single-use student activation code |
| `GET`/`PUT`/`POST` | `/api/admin/connector/` | Admin | Configure local connector, test health, register device |
| `DELETE` | `/api/admin/connector/devices/<id>/` | Admin | Revoke connector device |
| `GET`/`POST` | `/api/admin/workbooks/` | Admin | List/upload encrypted master Excel workbooks |
| `POST` | `/api/admin/workbooks/<id>/import/` | Admin | Import worksheet & auto-discover custom fields (incl. Batch & Graduation Year) |
| `GET` | `/api/admin/master-records/` | Admin | Paginated Master Data student browser with dependency & archival metadata |
| `GET` | `/api/master-records/facets/` | Faculty / Admin | Distinct live batches, graduation years, departments, and status counts |
| `POST` | `/api/admin/master-records/lifecycle/` | Admin | Dry-run preview (`dry_run: true`), `archive`, `restore`, or re-auth-gated `permanent_delete` |
| `GET`/`PUT` | `/api/admin/retention-policy/` | Admin | Inspect and update `MasterDataRetentionPolicy` (`retention_years`, dependency guards) |
| `GET`/`POST` | `/api/admin/templates/` | Admin / Permitted Faculty | List/upload PDF templates |
| `PATCH`/`POST`/`DELETE` | `/api/admin/templates/<id>/` | Admin / Permitted Faculty | Update placeholders, re-upload PDF, or delete template |
| `POST` | `/api/admin/templates/<id>/preview/` | Admin / Permitted Faculty | Render live Original-vs-Generated PNG preview |
| `GET` | `/api/admin/audit-logs/` & `/verify/` | Admin | View logs and verify SHA-256 hash chain |
| `GET`/`POST` | `/api/admin/backups/` | Admin (POST requires re-auth) | List and create verified encrypted `.ucbak` portal backups |
| `GET` | `/api/admin/jobs/` & `<id>/retry/` | Admin | Inspect background job queue and retry failed/cancelled jobs safely |
| `GET` | `/api/admin/system-metrics/` | Admin | Live HTTP latency, error rates, slow SQL, worker counts, and queue telemetry |
| `GET`/`POST` | `/api/admin/app-services/` | Admin (POST requires re-auth) | Online application service health & safe `start_worker`/`restart_worker`/`restart_web` controls |
| `GET`/`POST` | `/api/admin/server-ops/incidents/` | Admin | List active/resolved operational incidents and record resolution notes |
| `GET`/`POST` | `/api/admin/server-ops/telemetry/`, `logs/`, `control/` | LAN Admin (`IsPrivateLanAdmin`) | Host OS CPU/RAM/disk/SMART telemetry, redacted SSH/sys logs, and host `systemctl` controls |
