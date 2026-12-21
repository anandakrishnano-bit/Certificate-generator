"""Root URL routing for CMS (Certificate Management System) API."""

from django.http import HttpResponse, JsonResponse
from django.urls import path, re_path
from django.views.generic import TemplateView

from apps.accounts.views import (
    AdminFacultyPermissionsView,
    AdminPasswordResetDecisionView,
    AdminPasswordResetRequestListView,
    AdminResetPasswordIssueView,
    AdminRevokeSessionsView,
    AdminRotateKeysView,
    AdminUserDetailView,
    AdminUserHistoryView,
    AdminUserListCreateView,
    AdminUserRestoreView,
    ChangePasswordView,
    CsrfInitView,
    ForgotPasswordRequestView,
    LoginView,
    LogoutView,
    MeView,
    MfaBackupCodesView,
    MfaDisableView,
    MfaEnableView,
    MfaSetupView,
    PasswordResetConfirmView,
    PortalContextView,
    ReauthenticateView,
    RevokeOtherSessionsView,
    StudentLoginInitiateView,
    StudentLoginVerifyView,
    UserSessionsView,
)
from apps.audit.views import (
    AdminAppServiceStatusView,
    AdminAuditLogView,
    AdminAuditVerifyView,
    AdminBackupClearView,
    AdminBackupDownloadView,
    AdminBackupListCreateView,
    AdminBackupRestoreView,
    AdminBackupVerifyView,
    AdminIncidentListView,
    AdminIncidentResolveView,
    AdminServerControlView,
    AdminServerLogsView,
    AdminServerTelemetryView,
    AdminSystemMetricsView,
    EventPulseView,
    HealthCheckView,
    NotificationListView,
)
from apps.certificates.views import (
    AdminBatchGenerateView,
    AdminCancelJobView,
    AdminDashboardView,
    AdminGenerateCertificateView,
    AdminJobListView,
    AdminJobRetryView,
    AdminRequestDecisionView,
    AdminRequestDetailView,
    AdminRequestListView,
    AdminRevokeCertificateView,
    AttachmentDownloadView,
    BackgroundJobStatusView,
    CertificateDownloadPermissionView,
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
    AdminConnectorConfigView,
    AdminConnectorDeviceDetailView,
    AdminMasterDataLifecycleView,
    AdminMasterRecordListView,
    AdminRetentionPolicyView,
    AdminWipeOperationalDataView,
    AdminWorkbookColumnsView,
    AdminWorkbookDetailView,
    AdminWorkbookImportView,
    AdminWorkbookListUploadView,
    AdminWorkbookRecordsView,
    AdminWorkbookRestoreView,
    AdminWorkbookSchemaView,
    CertificateFieldDetailView,
    CertificateFieldListCreateView,
    ExportMasterRecordsView,
    FacultyRecordVerificationBatchView,
    FacultyRecordVerificationDetailView,
    FieldCategoryListCreateView,
    MasterRecordFacetsView,
    PortalConfigurationView,
    StudentProfileDetailsView,
)

urlpatterns = [
    # Public Health Check & Portal Context
    path("api/health/", HealthCheckView.as_view()),
    path("api/events/pulse/", EventPulseView.as_view()),
    path("api/portal/context/", PortalContextView.as_view()),

    # Auth & Security
    path("api/auth/csrf/", CsrfInitView.as_view()),
    path("api/auth/login/", LoginView.as_view()),
    path("api/auth/student/initiate/", StudentLoginInitiateView.as_view()),
    path("api/auth/student/verify/", StudentLoginVerifyView.as_view()),
    path("api/auth/logout/", LogoutView.as_view()),
    path("api/auth/me/", MeView.as_view()),
    path("api/auth/change-password/", ChangePasswordView.as_view()),
    path("api/auth/forgot-password/", ForgotPasswordRequestView.as_view()),
    path("api/auth/reset-password/", PasswordResetConfirmView.as_view()),
    path("api/auth/mfa/setup/", MfaSetupView.as_view()),
    path("api/auth/mfa/enable/", MfaEnableView.as_view()),
    path("api/auth/mfa/disable/", MfaDisableView.as_view()),
    path("api/auth/mfa/backup-codes/", MfaBackupCodesView.as_view()),
    path("api/auth/sessions/", UserSessionsView.as_view()),
    path("api/auth/sessions/revoke-others/", RevokeOtherSessionsView.as_view()),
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
    path("api/attachments/<uuid:attachment_id>/download/", AttachmentDownloadView.as_view()),
    path("api/certificates/<uuid:cert_id>/download/", CertificateDownloadView.as_view()),
    path("api/certificates/<uuid:cert_id>/download-permission/", CertificateDownloadPermissionView.as_view()),

    # Faculty Portal
    path("api/faculty/dashboard/", FacultyDashboardView.as_view()),
    path("api/faculty/requests/", FacultyRequestListView.as_view()),
    path("api/faculty/requests/<uuid:request_id>/", FacultyRequestDetailView.as_view()),
    path("api/faculty/requests/<uuid:request_id>/decision/", FacultyRequestDecisionView.as_view()),
    path("api/faculty/requests/<uuid:request_id>/generate/", FacultyGenerateCertificateView.as_view()),
    path("api/faculty/requests/batch-generate/", FacultyBatchGenerateView.as_view()),
    path("api/faculty/requests/batch-generate-job/", FacultyBatchGenerateJobView.as_view()),
    path("api/faculty/jobs/<uuid:job_id>/", BackgroundJobStatusView.as_view()),
    path("api/faculty/record-verifications/", FacultyRecordVerificationBatchView.as_view()),
    path("api/faculty/record-verifications/<uuid:batch_id>/", FacultyRecordVerificationDetailView.as_view()),

    # Administrator Portal & Dynamic Field Registry
    path("api/admin/dashboard/", AdminDashboardView.as_view()),
    path("api/admin/certificate-requests/", AdminRequestListView.as_view()),
    path("api/admin/certificate-requests/batch-generate/", AdminBatchGenerateView.as_view()),
    path("api/admin/certificate-requests/<uuid:request_id>/", AdminRequestDetailView.as_view()),
    path("api/admin/certificate-requests/<uuid:request_id>/decision/", AdminRequestDecisionView.as_view()),
    path("api/admin/certificate-requests/<uuid:request_id>/generate/", AdminGenerateCertificateView.as_view()),
    path("api/admin/certificates/<uuid:cert_id>/revoke/", AdminRevokeCertificateView.as_view()),
    path("api/admin/jobs/<uuid:job_id>/cancel/", AdminCancelJobView.as_view()),
    path("api/admin/jobs/", AdminJobListView.as_view()),
    path("api/admin/jobs/<uuid:job_id>/retry/", AdminJobRetryView.as_view()),
    path("api/admin/users/", AdminUserListCreateView.as_view()),
    path("api/admin/users/<uuid:user_id>/", AdminUserDetailView.as_view()),
    path("api/admin/users/<uuid:user_id>/restore/", AdminUserRestoreView.as_view()),
    path("api/admin/users/<uuid:user_id>/history/", AdminUserHistoryView.as_view()),
    path("api/admin/users/<uuid:user_id>/permissions/", AdminFacultyPermissionsView.as_view()),
    path("api/admin/users/<uuid:user_id>/reset-password/", AdminResetPasswordIssueView.as_view()),
    path("api/admin/users/<uuid:user_id>/revoke-sessions/", AdminRevokeSessionsView.as_view()),
    path("api/admin/password-reset-requests/", AdminPasswordResetRequestListView.as_view()),
    path("api/admin/password-reset-requests/<uuid:req_id>/decision/", AdminPasswordResetDecisionView.as_view()),
    path("api/admin/connector/", AdminConnectorConfigView.as_view()),
    path("api/admin/connector/devices/<uuid:device_id>/", AdminConnectorDeviceDetailView.as_view()),
    path("api/admin/security/rotate-keys/", AdminRotateKeysView.as_view()),
    path("api/admin/backups/", AdminBackupListCreateView.as_view()),
    path("api/admin/backups/clear/", AdminBackupClearView.as_view()),
    path("api/admin/backups/<str:filename>/verify/", AdminBackupVerifyView.as_view()),
    path("api/admin/backups/<str:filename>/download/", AdminBackupDownloadView.as_view()),
    path("api/admin/backups/<str:filename>/restore/", AdminBackupRestoreView.as_view()),
    path("api/admin/workbooks/", AdminWorkbookListUploadView.as_view()),
    path("api/admin/workbooks/schema/", AdminWorkbookSchemaView.as_view()),
    path("api/admin/workbooks/<uuid:workbook_id>/", AdminWorkbookDetailView.as_view()),
    path("api/admin/workbooks/<uuid:workbook_id>/import/", AdminWorkbookImportView.as_view()),
    path("api/admin/workbooks/<uuid:workbook_id>/restore/", AdminWorkbookRestoreView.as_view()),
    path("api/admin/workbooks/<uuid:workbook_id>/records/", AdminWorkbookRecordsView.as_view()),
    path("api/admin/workbooks/<uuid:workbook_id>/columns/", AdminWorkbookColumnsView.as_view()),
    path("api/master-records/facets/", MasterRecordFacetsView.as_view()),
    path("api/admin/master-records/", AdminMasterRecordListView.as_view()),
    path("api/admin/master-records/facets/", MasterRecordFacetsView.as_view()),
    path("api/admin/master-records/lifecycle/", AdminMasterDataLifecycleView.as_view()),
    path("api/admin/master-records/wipe-all/", AdminWipeOperationalDataView.as_view()),
    path("api/admin/retention-policy/", AdminRetentionPolicyView.as_view()),
    path("api/admin/portal-config/", PortalConfigurationView.as_view()),
    path("api/portal/config/", PortalConfigurationView.as_view()),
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
    path("api/admin/system-metrics/", AdminSystemMetricsView.as_view()),
    path("api/admin/app-services/", AdminAppServiceStatusView.as_view()),
    path("api/admin/server-ops/telemetry/", AdminServerTelemetryView.as_view()),
    path("api/admin/server-ops/logs/", AdminServerLogsView.as_view()),
    path("api/admin/server-ops/control/", AdminServerControlView.as_view()),
    path("api/admin/server-ops/incidents/", AdminIncidentListView.as_view()),
    path("api/admin/server-ops/incidents/<uuid:incident_id>/resolve/", AdminIncidentResolveView.as_view()),
    # Single-origin SPA fallback in production
    re_path(r"^(?!api/).*$", TemplateView.as_view(template_name="index.html")),
]


def _safe_error_response(request, status_code: int, message: str):
    if getattr(request, "path", "").startswith("/api/"):
        return JsonResponse({"detail": message}, status=status_code)
    return HttpResponse(message, status=status_code, content_type="text/plain; charset=utf-8")


def custom_bad_request(request, exception=None):
    return _safe_error_response(request, 400, "Invalid request.")


def custom_permission_denied(request, exception=None):
    return _safe_error_response(request, 403, "Access denied.")


def custom_page_not_found(request, exception=None):
    return _safe_error_response(request, 404, "Requested resource was not found.")


def custom_server_error(request):
    return _safe_error_response(request, 500, "Unable to complete request right now.")


handler400 = "config.urls.custom_bad_request"
handler403 = "config.urls.custom_permission_denied"
handler404 = "config.urls.custom_page_not_found"
handler500 = "config.urls.custom_server_error"
