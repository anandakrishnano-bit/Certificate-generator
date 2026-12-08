"""Root URL routing for UniCertPortal API."""

from django.urls import path, re_path
from django.views.generic import TemplateView

from apps.accounts.views import (
    AdminFacultyPermissionsView,
    AdminResetPasswordIssueView,
    AdminRevokeSessionsView,
    AdminRotateKeysView,
    AdminUserDetailView,
    AdminUserListCreateView,
    ChangePasswordView,
    CsrfInitView,
    ForgotPasswordRequestView,
    LoginView,
    LogoutView,
    MeView,
    MfaBackupCodesView,
    MfaEnableView,
    MfaSetupView,
    PasswordResetConfirmView,
    ReauthenticateView,
)
from apps.audit.views import (
    AdminAuditLogView,
    AdminAuditVerifyView,
    AdminBackupListCreateView,
    HealthCheckView,
    NotificationListView,
)
from apps.certificates.views import (
    AdminDashboardView,
    BackgroundJobStatusView,
    CertificateDownloadView,
    CertificateTypeDetailView,
    CertificateTypeListCreateView,
    CertificateTypeQuestionsView,
    EventListCreateView,
    FacultyBatchGenerateJobView,
    FacultyBatchGenerateView,
    FacultyDashboardView,
    FacultyGenerateCertificateView,
    FacultyRequestDecisionView,
    FacultyRequestDetailView,
    FacultyRequestListView,
    QuestionManageView,
    StudentAttachmentUploadView,
    StudentCertificateTypeListView,
    StudentRequestListCreateView,
    StudentRequestResubmitView,
    TemplateDetailView,
    TemplatePreviewView,
    TemplateUploadListView,
)
from apps.masterdata.views import (
    AdminWorkbookImportView,
    AdminWorkbookListUploadView,
    CertificateFieldDetailView,
    CertificateFieldListCreateView,
    ExportMasterRecordsView,
    FieldCategoryListCreateView,
    StudentProfileDetailsView,
)

urlpatterns = [
    # Public Health Check
    path("api/health/", HealthCheckView.as_view()),

    # Auth & Security
    path("api/auth/csrf/", CsrfInitView.as_view()),
    path("api/auth/login/", LoginView.as_view()),
    path("api/auth/logout/", LogoutView.as_view()),
    path("api/auth/me/", MeView.as_view()),
    path("api/auth/change-password/", ChangePasswordView.as_view()),
    path("api/auth/forgot-password/", ForgotPasswordRequestView.as_view()),
    path("api/auth/reset-password/", PasswordResetConfirmView.as_view()),
    path("api/auth/mfa/setup/", MfaSetupView.as_view()),
    path("api/auth/mfa/enable/", MfaEnableView.as_view()),
    path("api/auth/mfa/backup-codes/", MfaBackupCodesView.as_view()),
    path("api/auth/reauthenticate/", ReauthenticateView.as_view()),

    # Notifications
    path("api/notifications/", NotificationListView.as_view()),

    # Student Portal
    path("api/student/profile/", StudentProfileDetailsView.as_view()),
    path("api/student/certificate-types/", StudentCertificateTypeListView.as_view()),
    path("api/student/certificate-types/<uuid:type_id>/questions/", CertificateTypeQuestionsView.as_view()),
    path("api/student/requests/", StudentRequestListCreateView.as_view()),
    path("api/student/requests/<uuid:request_id>/resubmit/", StudentRequestResubmitView.as_view()),
    path("api/student/requests/<uuid:request_id>/attachments/", StudentAttachmentUploadView.as_view()),
    path("api/certificates/<uuid:cert_id>/download/", CertificateDownloadView.as_view()),

    # Faculty Portal
    path("api/faculty/dashboard/", FacultyDashboardView.as_view()),
    path("api/faculty/requests/", FacultyRequestListView.as_view()),
    path("api/faculty/requests/<uuid:request_id>/", FacultyRequestDetailView.as_view()),
    path("api/faculty/requests/<uuid:request_id>/decision/", FacultyRequestDecisionView.as_view()),
    path("api/faculty/requests/<uuid:request_id>/generate/", FacultyGenerateCertificateView.as_view()),
    path("api/faculty/requests/batch-generate/", FacultyBatchGenerateView.as_view()),
    path("api/faculty/requests/batch-generate-job/", FacultyBatchGenerateJobView.as_view()),
    path("api/faculty/jobs/<uuid:job_id>/", BackgroundJobStatusView.as_view()),

    # Administrator Portal & Dynamic Field Registry
    path("api/admin/dashboard/", AdminDashboardView.as_view()),
    path("api/admin/users/", AdminUserListCreateView.as_view()),
    path("api/admin/users/<uuid:user_id>/", AdminUserDetailView.as_view()),
    path("api/admin/users/<uuid:user_id>/permissions/", AdminFacultyPermissionsView.as_view()),
    path("api/admin/users/<uuid:user_id>/reset-password/", AdminResetPasswordIssueView.as_view()),
    path("api/admin/users/<uuid:user_id>/revoke-sessions/", AdminRevokeSessionsView.as_view()),
    path("api/admin/security/rotate-keys/", AdminRotateKeysView.as_view()),
    path("api/admin/backups/", AdminBackupListCreateView.as_view()),
    path("api/admin/workbooks/", AdminWorkbookListUploadView.as_view()),
    path("api/admin/workbooks/<uuid:workbook_id>/import/", AdminWorkbookImportView.as_view()),
    path("api/admin/export-records/", ExportMasterRecordsView.as_view()),
    path("api/admin/field-categories/", FieldCategoryListCreateView.as_view()),
    path("api/admin/fields/", CertificateFieldListCreateView.as_view()),
    path("api/admin/fields/<uuid:field_id>/", CertificateFieldDetailView.as_view()),
    path("api/admin/events/", EventListCreateView.as_view()),
    path("api/admin/certificate-types/", CertificateTypeListCreateView.as_view()),
    path("api/admin/certificate-types/<uuid:type_id>/", CertificateTypeDetailView.as_view()),
    path("api/admin/certificate-types/<uuid:type_id>/questions/", QuestionManageView.as_view()),
    path("api/admin/templates/", TemplateUploadListView.as_view()),
    path("api/admin/templates/<uuid:template_id>/", TemplateDetailView.as_view()),
    path("api/admin/templates/<uuid:template_id>/preview/", TemplatePreviewView.as_view()),
    path("api/admin/audit-logs/", AdminAuditLogView.as_view()),
    path("api/admin/audit-logs/verify/", AdminAuditVerifyView.as_view()),
    # Single-origin SPA fallback in production
    re_path(r"^(?!api/).*$", TemplateView.as_view(template_name="index.html")),
]
