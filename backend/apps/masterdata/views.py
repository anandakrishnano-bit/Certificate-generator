"""Master Excel upload, dynamic Certificate Fields registry, and controlled export endpoints."""

from __future__ import annotations

import ipaddress
import io
from pathlib import Path
import secrets
import threading
from urllib.parse import urlparse

import openpyxl
from django.conf import settings
from django.db import close_old_connections, connection, transaction
from django.db.models import Count, Q
from django.db.models.functions import Lower
from django.http import HttpResponse
from django.utils import timezone
from rest_framework import status
from rest_framework.parsers import JSONParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from config.exceptions import safe_error_message
from apps.accounts.auth_utils import has_recent_reauth, parse_positive_int, parse_strict_bool
from apps.accounts.crypto_utils import encrypt_text
from apps.accounts.models import FacultyPermission, StudentLoginChallenge, User, UserRole, UserSession
from apps.accounts.permissions import IsActivePortalUser, IsAdminRole, IsFacultyOrAdmin, IsStudentRole, faculty_has_perm
from apps.accounts.storage_backend import private_storage
from apps.audit.models import AuditLog, Notification
from apps.audit.services import record_audit
from apps.certificates.jobs import execute_job
from apps.certificates.models import (
    BackgroundJob,
    CertificateRequest,
    CertificateTemplate,
    CertificateType,
    Event,
    IssuedCertificate,
    JobStatus,
    QuestionDefinition,
    RequestAttachment,
)
from apps.masterdata.connector_service import (
    call_local_connector,
    fetch_official_records_for_user,
    get_connector_config,
    get_permitted_field_keys_for_user,
)
from apps.masterdata.excel_engine import (
    _infer_standard_key_from_header,
    _normalize_field_key,
    import_and_discover_fields,
    inspect_workbook_sheet_columns,
    store_encrypted_workbook,
)
from apps.masterdata.lifecycle_service import (
    execute_lifecycle_operation,
    filter_master_records,
    get_master_record_facets,
    get_portal_configuration,
    get_retention_policy,
    serialize_master_record,
)
from apps.masterdata.models import (
    CertificateField,
    ConnectorDevice,
    FieldCategory,
    FieldConfigHistory,
    MasterDataRetentionPolicy,
    MasterWorkbook,
    PortalConfiguration,
    RecordVerificationBatch,
    StudentMasterRecord,
    WorkbookImportStatus,
)


def _safe_excel_cell(val) -> str | int | float:
    """Neutralize spreadsheet formula injection characters (=, +, -, @, tab, CR) before export."""
    if val is None:
        return ""
    if isinstance(val, (int, float)) and not isinstance(val, bool):
        return val
    text = str(val)
    if text and text[0] in ("=", "+", "-", "@", "\t", "\r"):
        return f"'{text}"
    return text


def _validate_connector_url(raw_url: str) -> str:
    """Validate local connector URL and block dangerous schemes and cloud-metadata SSRF targets."""
    url = str(raw_url or "").strip()
    if not url:
        return ""
    parsed = urlparse(url)
    scheme = parsed.scheme.lower()
    allow_http = bool(getattr(settings, "DEBUG", False) or getattr(settings, "ALLOW_HTTP_LOCAL_CONNECTOR", False))
    if scheme not in (("https", "http") if allow_http else ("https",)):
        raise ValueError(
            "Connector URL must use HTTPS." if not allow_http else "Connector URL must use HTTP or HTTPS."
        )
    host = (parsed.hostname or "").strip().lower()
    if not host:
        raise ValueError("Connector URL must specify a valid hostname or IP address.")
    if host in ("0.0.0.0", "169.254.169.254", "metadata.google.internal"):
        raise ValueError("Connector URL target host is not permitted.")
    try:
        ip_obj = ipaddress.ip_address(host)
        if ip_obj.is_link_local or ip_obj.is_unspecified or ip_obj.is_multicast:
            raise ValueError("Connector URL IP range is not permitted.")
    except ValueError as exc:
        if "not permitted" in str(exc):
            raise
    return url


def _serialize_field(f: CertificateField, *, include_internal: bool = True) -> dict:
    data = {
        "id": str(f.id),
        "key": f.key,
        "label": f.label,
        "category_id": str(f.category_id),
        "category_name": f.category.name,
        "data_type": f.data_type,
        "default_value": f.default_value,
        "missing_behavior": f.missing_behavior,
        "is_mandatory": f.is_mandatory,
        "is_auto_generated": f.is_auto_generated,
        "is_enabled": f.is_enabled,
        "is_column_missing": f.is_column_missing,
        "is_system_standard": f.is_system_standard,
        "visible_to_student": f.visible_to_student,
        "visible_to_faculty": f.visible_to_faculty,
        "usable_in_certificate": f.usable_in_certificate,
        "exportable": f.exportable,
        "allowed_certificate_type_ids": f.allowed_certificate_type_ids,
        "formatting_json": f.formatting_json,
    }
    if include_internal:
        data.update(
            {
                "source_workbook_id": str(f.source_workbook_id) if f.source_workbook_id else None,
                "source_sheet": f.source_sheet,
                "source_column": f.source_column,
                "previous_column_names": f.previous_column_names,
            }
        )
    return data


def _serialize_workbook(w: MasterWorkbook, record_count: int | None = None, active_record_count: int | None = None) -> dict:
    if record_count is None:
        record_count = StudentMasterRecord.objects.filter(workbook=w).count()
    if active_record_count is None:
        active_record_count = StudentMasterRecord.objects.filter(workbook=w, is_archived=False).count()
    return {
        "id": str(w.id),
        "original_filename": w.original_filename,
        "sheet_names": w.sheet_names,
        "selected_sheet": w.selected_sheet,
        "detected_headers": w.detected_headers,
        "duplicate_headers": w.duplicate_headers,
        "total_rows": w.total_rows,
        "valid_rows": w.valid_rows,
        "duplicate_rows": w.duplicate_rows,
        "missing_field_rows": w.missing_field_rows,
        "record_count": record_count,
        "active_record_count": active_record_count,
        "import_status": w.import_status,
        "import_status_label": w.get_import_status_display(),
        "uploaded_by_name": w.uploaded_by.full_name if w.uploaded_by else "",
        "uploaded_at": w.uploaded_at.isoformat(),
        "is_active": w.is_active,
        "is_deleted": w.is_deleted,
        "deleted_at": w.deleted_at.isoformat() if w.deleted_at else None,
        "deleted_by_name": w.deleted_by.full_name if w.deleted_by else "",
        "delete_reason": w.delete_reason,
    }


def _workbook_impact(mw: MasterWorkbook) -> dict:
    recs = list(StudentMasterRecord.objects.filter(workbook=mw).only("id", "registration_number", "is_archived"))
    regs = [r.registration_number for r in recs if r.registration_number]
    users = list(User.objects.filter(registration_number__in=regs, role=UserRole.STUDENT).only("id", "registration_number")) if regs else []
    user_by_reg = {u.registration_number.casefold(): u.id for u in users}
    uids = [u.id for u in users]
    req_student_ids = set(CertificateRequest.objects.filter(student_id__in=uids).values_list("student_id", flat=True)) if uids else set()
    cert_student_ids = set(IssuedCertificate.objects.filter(student_id__in=uids).values_list("student_id", flat=True)) if uids else set()
    dep_uids = req_student_ids | cert_student_ids

    referenced_count = 0
    unreferenced_count = 0
    for r in recs:
        uid = user_by_reg.get(r.registration_number.casefold())
        if uid and uid in dep_uids:
            referenced_count += 1
        else:
            unreferenced_count += 1

    return {
        "workbook_id": str(mw.id),
        "original_filename": mw.original_filename,
        "is_deleted": mw.is_deleted,
        "record_count": len(recs),
        "active_record_count": sum(1 for r in recs if not r.is_archived),
        "referenced_record_count": referenced_count,
        "unreferenced_record_count": unreferenced_count,
        "storage_file_exists": private_storage.exists(f"workbooks/{mw.encrypted_storage_name}"),
    }


class AdminWorkbookListUploadView(APIView):
    permission_classes = [IsAdminRole]
    parser_classes = [MultiPartParser]

    def get(self, request):
        include_deleted = str(request.query_params.get("include_deleted", "")).lower() == "true"
        active_wbs = list(MasterWorkbook.objects.filter(is_deleted=False).select_related("uploaded_by", "deleted_by")[:50])
        deleted_wbs = list(MasterWorkbook.objects.filter(is_deleted=True).select_related("uploaded_by", "deleted_by")[:50])
        all_ids = [w.id for w in [*active_wbs, *deleted_wbs]]
        counts_rows = (
            StudentMasterRecord.objects.filter(workbook_id__in=all_ids)
            .values("workbook_id")
            .annotate(total=Count("id"), active=Count("id", filter=Q(is_archived=False)))
            if all_ids
            else []
        )
        cnt_map = {str(r["workbook_id"]): (r["total"], r["active"]) for r in counts_rows}

        active_serialized = [
            _serialize_workbook(w, *cnt_map.get(str(w.id), (0, 0))) for w in active_wbs
        ]
        deleted_serialized = [
            _serialize_workbook(w, *cnt_map.get(str(w.id), (0, 0))) for w in deleted_wbs
        ]
        return Response(
            {
                "results": [*active_serialized, *deleted_serialized] if include_deleted else active_serialized,
                "active_workbooks": active_serialized,
                "deleted_workbooks": deleted_serialized,
            }
        )

    def post(self, request):
        upload = request.FILES.get("file")
        if not upload:
            return Response({"detail": "No Excel file uploaded."}, status=status.HTTP_400_BAD_REQUEST)
        raw_bytes = upload.read()
        try:
            mw = store_encrypted_workbook(raw_bytes, upload.name, request.user)
        except Exception as exc:
            return Response(
                {"detail": safe_error_message(exc, "Unable to read the uploaded workbook file. Verify it is a valid .xlsx or .xlsm workbook.")},
                status=status.HTTP_400_BAD_REQUEST,
            )

        record_audit(
            action="master_workbook_uploaded",
            request=request,
            target_type="MasterWorkbook",
            target_id=str(mw.id),
            details={"filename": mw.original_filename, "sheets": mw.sheet_names},
        )
        return Response(
            {
                "workbook": {
                    "id": str(mw.id),
                    "original_filename": mw.original_filename,
                    "sheet_names": mw.sheet_names,
                    "selected_sheet": mw.selected_sheet,
                    "detected_headers": mw.detected_headers,
                    "columns": _schema_columns_for_workbook(mw),
                }
            },
            status=status.HTTP_201_CREATED,
        )


class AdminWorkbookImportView(APIView):
    permission_classes = [IsAdminRole]

    def post(self, request, workbook_id):
        mw = MasterWorkbook.objects.filter(id=workbook_id).first()
        if not mw:
            return Response({"detail": "Workbook not found."}, status=status.HTTP_404_NOT_FOUND)
        sheet_name = str(request.data.get("sheet_name") or mw.selected_sheet or "").strip()
        column_overrides = request.data.get("column_overrides") or {}
        wb_password = request.data.get("workbook_password") or None
        raw_vis_cols = request.data.get("student_visible_columns", None)
        if raw_vis_cols is not None:
            if not isinstance(raw_vis_cols, list):
                return Response(
                    {"detail": "student_visible_columns must be a list of column names or field keys."},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            student_visible_columns = [str(x).strip() for x in raw_vis_cols if str(x).strip()]
        else:
            student_visible_columns = None

        try:
            async_mode = parse_strict_bool(request.data.get("async", False), "async")
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        if async_mode:
            from apps.certificates.jobs import enqueue_excel_import

            job = enqueue_excel_import(
                actor_id=request.user.id,
                workbook_id=str(mw.id),
                sheet_name=sheet_name,
                column_overrides=column_overrides,
                student_visible_columns=student_visible_columns,
            )
            return Response({"job_id": str(job.id), "status": job.status}, status=status.HTTP_202_ACCEPTED)

        try:
            summary = import_and_discover_fields(
                mw,
                sheet_name=sheet_name,
                column_overrides=column_overrides,
                actor=request.user,
                workbook_password=wb_password,
                student_visible_columns=student_visible_columns,
            )
        except Exception as exc:
            safe_msg = safe_error_message(exc, "Unable to import the selected worksheet. Verify the sheet name, password, and format.")
            mw.import_status = WorkbookImportStatus.FAILED
            mw.import_issues = [{"row": 0, "issues": [safe_msg]}]
            mw.save(update_fields=["import_status", "import_issues"])
            return Response({"detail": safe_msg}, status=status.HTTP_400_BAD_REQUEST)

        record_audit(
            action="master_workbook_imported",
            request=request,
            target_type="MasterWorkbook",
            target_id=str(mw.id),
            details={
                "sheet": sheet_name,
                "total_rows": summary["total_rows"],
                "valid_rows": summary["valid_rows"],
                "newly_discovered": summary["newly_discovered_fields"],
            },
        )
        return Response(summary)


class AdminWorkbookDetailView(APIView):
    """Inspect deletion impact, soft-delete (reversible), or permanently purge a specific Excel dataset."""

    permission_classes = [IsAdminRole]
    parser_classes = [JSONParser]

    def get(self, request, workbook_id):
        mw = MasterWorkbook.objects.filter(id=workbook_id).first()
        if not mw:
            return Response({"detail": "Excel dataset not found."}, status=status.HTTP_404_NOT_FOUND)
        return Response({"workbook": _serialize_workbook(mw), "impact": _workbook_impact(mw)})

    def delete(self, request, workbook_id):
        mw = MasterWorkbook.objects.filter(id=workbook_id).first()
        if not mw:
            return Response({"detail": "Excel dataset not found."}, status=status.HTTP_404_NOT_FOUND)

        try:
            permanent = (
                parse_strict_bool(request.query_params.get("permanent", False), "permanent")
                or parse_strict_bool(request.data.get("permanent", False), "permanent")
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        reason = str(request.data.get("reason", "") or request.query_params.get("reason", "")).strip()
        confirm_phrase = str(request.data.get("confirm_phrase", "") or request.query_params.get("confirm_phrase", "")).strip()
        impact = _workbook_impact(mw)

        if permanent:
            if not has_recent_reauth(request):
                return Response(
                    {"detail": "Password re-authentication is required before permanently purging a Master Excel dataset.", "reauth_required": True},
                    status=status.HTTP_403_FORBIDDEN,
                )
            if confirm_phrase != "PERMANENTLY DELETE":
                return Response(
                    {"detail": "Type exact confirmation phrase 'PERMANENTLY DELETE' to permanently purge this Excel dataset."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

            recs = list(StudentMasterRecord.objects.filter(workbook=mw))
            regs = [r.registration_number for r in recs if r.registration_number]
            users = list(User.objects.filter(registration_number__in=regs, role=UserRole.STUDENT).only("id", "registration_number")) if regs else []
            user_by_reg = {u.registration_number.casefold(): u.id for u in users}
            uids = [u.id for u in users]
            dep_uids = (
                (set(CertificateRequest.objects.filter(student_id__in=uids).values_list("student_id", flat=True)) if uids else set())
                | (set(IssuedCertificate.objects.filter(student_id__in=uids).values_list("student_id", flat=True)) if uids else set())
            )

            preserved_count = 0
            deleted_count = 0
            with transaction.atomic():
                for rec in recs:
                    uid = user_by_reg.get(rec.registration_number.casefold())
                    if uid and uid in dep_uids:
                        # Keep dependency-linked record safely archived & unlinked so certificates never break
                        rec.workbook = None
                        rec.is_archived = True
                        rec.dataset_archived = True
                        rec.archive_reason = f"Retained for certificate history after purge of '{mw.original_filename}'"
                        rec.archived_at = rec.archived_at or timezone.now()
                        rec.archived_by = request.user
                        rec.save(update_fields=["workbook", "is_archived", "dataset_archived", "archive_reason", "archived_at", "archived_by"])
                        preserved_count += 1
                    else:
                        rec.delete()
                        deleted_count += 1

                CertificateField.objects.filter(source_workbook=mw).update(source_workbook=None)
                filename = mw.original_filename
                storage_name = mw.encrypted_storage_name
                cleanup_job = (
                    BackgroundJob.objects.create(
                        job_type="STORAGE_DELETE",
                        status=JobStatus.QUEUED,
                        idempotency_key=f"storage-delete:workbook:{workbook_id}",
                        total_items=1,
                        max_attempts=5,
                        payload_json={
                            "relative_path": f"workbooks/{storage_name}",
                            "source": "MasterWorkbook",
                            "source_id": str(workbook_id),
                            "filename": filename,
                        },
                        created_by=request.user,
                    )
                    if storage_name
                    else None
                )
                mw.delete()

            cleanup_status = "SKIPPED"
            cleanup_job_id = None
            if cleanup_job is not None:
                execute_job(str(cleanup_job.id), worker_id="inline-storage-cleanup")
                cleanup_job.refresh_from_db()
                cleanup_status = cleanup_job.status
                cleanup_job_id = str(cleanup_job.id)

            record_audit(
                action="master_workbook_permanently_purged",
                request=request,
                target_type="MasterWorkbook",
                target_id=str(workbook_id),
                details={
                    "filename": filename,
                    "reason": reason or "Admin permanent dataset purge",
                    "deleted_records": deleted_count,
                    "preserved_certificate_records": preserved_count,
                    "storage_cleanup_status": cleanup_status,
                    "storage_cleanup_job_id": cleanup_job_id,
                },
            )
            cleanup_note = (
                ""
                if cleanup_status in ("COMPLETED", "SKIPPED")
                else f" Encrypted file removal could not finish immediately (status: {cleanup_status}, job: {cleanup_job_id}) and is scheduled for automatic retry."
            )
            return Response(
                {
                    "deletion_type": "permanent",
                    "filename": filename,
                    "deleted_records": deleted_count,
                    "preserved_certificate_records": preserved_count,
                    "storage_cleanup_status": cleanup_status,
                    "storage_cleanup_job_id": cleanup_job_id,
                    "detail": (
                        f"Permanently purged dataset '{filename}' and removed {deleted_count} unreferenced student row(s). "
                        f"{preserved_count} student record(s) with existing certificate history remain safely archived.{cleanup_note}"
                    ),
                }
            )

        if mw.is_deleted:
            return Response({"detail": "This Excel dataset is already in the recoverable deleted state."}, status=status.HTTP_400_BAD_REQUEST)

        now = timezone.now()
        archived_rows = 0
        with transaction.atomic():
            mw.is_deleted = True
            mw.is_active = False
            mw.import_status = WorkbookImportStatus.SOFT_DELETED
            mw.deleted_at = now
            mw.deleted_by = request.user
            mw.delete_reason = reason or "Soft-deleted by administrator"
            mw.save(update_fields=["is_deleted", "is_active", "import_status", "deleted_at", "deleted_by", "delete_reason"])

            recs = list(StudentMasterRecord.objects.filter(workbook=mw, is_archived=False))
            for rec in recs:
                rec.is_archived = True
                rec.dataset_archived = True
                rec.archived_at = now
                rec.archived_by = request.user
                rec.archive_reason = f"Dataset '{mw.original_filename}' soft-deleted"
                rec.save(update_fields=["is_archived", "dataset_archived", "archived_at", "archived_by", "archive_reason"])
                archived_rows += 1

            regs = [r.registration_number for r in recs if r.registration_number]
            if regs:
                stu_users = list(User.objects.filter(registration_number__in=regs, role=UserRole.STUDENT, is_active=True))
                if stu_users:
                    stu_ids = [u.id for u in stu_users]
                    UserSession.objects.filter(user_id__in=stu_ids, is_revoked=False).update(is_revoked=True)

        record_audit(
            action="master_workbook_soft_deleted",
            request=request,
            target_type="MasterWorkbook",
            target_id=str(mw.id),
            details={"filename": mw.original_filename, "archived_records": archived_rows, "reason": mw.delete_reason},
        )
        return Response(
            {
                "deletion_type": "soft",
                "workbook": _serialize_workbook(mw),
                "impact": impact,
                "archived_records": archived_rows,
                "detail": f"Soft-deleted '{mw.original_filename}'. {archived_rows} linked record(s) moved out of active workflows cleanly and can be restored anytime.",
            }
        )


class AdminWorkbookRestoreView(APIView):
    """Restore a soft-deleted Excel dataset and its dataset-archived student records."""

    permission_classes = [IsAdminRole]
    parser_classes = [JSONParser]

    def post(self, request, workbook_id):
        mw = MasterWorkbook.objects.filter(id=workbook_id, is_deleted=True).first()
        if not mw:
            return Response({"detail": "Soft-deleted Excel dataset not found."}, status=status.HTTP_404_NOT_FOUND)

        restored_rows = 0
        with transaction.atomic():
            mw.is_deleted = False
            mw.is_active = True
            mw.import_status = (
                WorkbookImportStatus.PARTIAL
                if (mw.duplicate_rows > 0 or mw.missing_field_rows > 0 or len(mw.duplicate_headers or []) > 0)
                else WorkbookImportStatus.IMPORTED
            )
            mw.deleted_at = None
            mw.deleted_by = None
            mw.delete_reason = ""
            mw.save(update_fields=["is_deleted", "is_active", "import_status", "deleted_at", "deleted_by", "delete_reason"])

            recs = list(StudentMasterRecord.objects.filter(workbook=mw, dataset_archived=True))
            for rec in recs:
                rec.is_archived = False
                rec.dataset_archived = False
                rec.archived_at = None
                rec.archived_by = None
                rec.archive_reason = ""
                rec.save(update_fields=["is_archived", "dataset_archived", "archived_at", "archived_by", "archive_reason"])
                restored_rows += 1

        record_audit(
            action="master_workbook_restored",
            request=request,
            target_type="MasterWorkbook",
            target_id=str(mw.id),
            details={"filename": mw.original_filename, "restored_records": restored_rows},
        )
        return Response(
            {
                "workbook": _serialize_workbook(mw),
                "restored_records": restored_rows,
                "detail": f"Restored '{mw.original_filename}' and {restored_rows} student record(s) to active workflows.",
            }
        )


class AdminWorkbookRecordsView(APIView):
    """Lazy-loaded, paginated, searchable Master Data viewer scoped to one uploaded Excel dataset (Admin-only)."""

    permission_classes = [IsAdminRole]

    def get(self, request, workbook_id):
        mw = MasterWorkbook.objects.filter(id=workbook_id).first()
        if not mw:
            return Response({"detail": "Excel dataset not found."}, status=status.HTTP_404_NOT_FOUND)

        q = str(request.query_params.get("q", "")).strip()
        page = parse_positive_int(request.query_params.get("page"), 1, min_val=1, max_val=10000)
        page_size = parse_positive_int(request.query_params.get("page_size"), 20, min_val=1, max_val=100)

        qs = StudentMasterRecord.objects.filter(workbook=mw).order_by("row_number", "registration_number")
        if q:
            qs = qs.filter(
                Q(registration_number__icontains=q)
                | Q(full_name__icontains=q)
                | Q(department__icontains=q)
                | Q(email__icontains=q)
                | Q(batch_label__icontains=q)
            )
        total = qs.count()
        offset = (page - 1) * page_size
        rows = list(qs[offset : offset + page_size])

        record_audit(
            action="admin_viewed_workbook_records",
            request=request,
            target_type="MasterWorkbook",
            target_id=str(mw.id),
            details={"page": page, "page_size": page_size, "query": q},
        )
        return Response(
            {
                "workbook": _serialize_workbook(mw, record_count=total if not q else None),
                "headers": mw.detected_headers or [],
                "total": total,
                "page": page,
                "page_size": page_size,
                "results": [
                    {
                        "id": str(r.id),
                        "row_number": r.row_number,
                        "registration_number": r.registration_number,
                        "full_name": r.full_name,
                        "department": r.department,
                        "email": r.email,
                        "batch_label": r.batch_label,
                        "graduation_year": r.graduation_year,
                        "is_valid": r.is_valid,
                        "is_archived": r.is_archived,
                        "import_issues": r.import_issues,
                        "raw_columns": r.raw_columns,
                    }
                    for r in rows
                ],
            }
        )


def _schema_columns_for_workbook(mw: MasterWorkbook, headers_override: list[str] | None = None) -> list[dict]:
    fields = list(CertificateField.objects.filter(source_workbook=mw))
    by_col = {f.source_column.strip().casefold(): f for f in fields if f.source_column}
    global_by_col = {
        f.source_column.strip().casefold(): f
        for f in CertificateField.objects.exclude(source_column="")
        if f.source_column
    }
    by_key = {f.key: f for f in CertificateField.objects.all()}
    cols: list[dict] = []
    for header in (headers_override if headers_override is not None else (mw.detected_headers or [])):
        inferred_key = _infer_standard_key_from_header(header) or _normalize_field_key(header)
        fobj = by_col.get(header.strip().casefold()) or global_by_col.get(header.strip().casefold()) or by_key.get(inferred_key)
        cols.append(
            {
                "column_name": header,
                "field_key": fobj.key if fobj else inferred_key,
                "field_label": fobj.label if fobj else header,
                "data_type": fobj.data_type if fobj else "text",
                "visible_to_student": bool(fobj.visible_to_student) if fobj else False,
                "is_duplicate_header": header.endswith(")") and " (Col " in header,
            }
        )
    return cols


class AdminWorkbookSchemaView(APIView):
    """Return dynamic Excel datasets and detected columns for Question Mapping (never leaks student data)."""

    permission_classes = [IsFacultyOrAdmin]

    def get(self, request):
        if request.user.role != UserRole.ADMIN and not faculty_has_perm(request.user, "can_manage_questions"):
            return Response({"detail": "Permission denied."}, status=status.HTTP_403_FORBIDDEN)
        wbs = list(MasterWorkbook.objects.filter(is_deleted=False).order_by("-uploaded_at")[:30])
        datasets = [
            {
                "id": str(w.id),
                "original_filename": w.original_filename,
                "selected_sheet": w.selected_sheet,
                "import_status": w.import_status,
                "duplicate_headers": w.duplicate_headers or [],
                "columns": _schema_columns_for_workbook(w),
            }
            for w in wbs
        ]
        all_fields = [
            {
                "key": f.key,
                "label": f.label,
                "data_type": f.data_type,
                "source_column": f.source_column,
                "source_workbook_id": str(f.source_workbook_id) if f.source_workbook_id else None,
            }
            for f in CertificateField.objects.filter(is_enabled=True).order_by("label")
        ]
        return Response({"datasets": datasets, "fields": all_fields})


class AdminWorkbookColumnsView(APIView):
    """Return dynamic column schema for a specific Master Excel dataset (and optional sheet)."""

    permission_classes = [IsFacultyOrAdmin]

    def get(self, request, workbook_id):
        if request.user.role != UserRole.ADMIN and not faculty_has_perm(request.user, "can_manage_questions"):
            return Response({"detail": "Permission denied."}, status=status.HTTP_403_FORBIDDEN)
        mw = MasterWorkbook.objects.filter(id=workbook_id, is_deleted=False).first()
        if not mw:
            return Response({"detail": "Active Excel dataset not found."}, status=status.HTTP_404_NOT_FOUND)
        req_sheet = str(request.query_params.get("sheet", "")).strip()
        if req_sheet and req_sheet != mw.selected_sheet:
            try:
                eff_sheet, hdrs, dup_cols = inspect_workbook_sheet_columns(mw, req_sheet)
            except Exception as exc:
                return Response(
                    {"detail": safe_error_message(exc, "Unable to read headers from the requested sheet.")},
                    status=status.HTTP_400_BAD_REQUEST,
                )
            return Response(
                {
                    "workbook_id": str(mw.id),
                    "original_filename": mw.original_filename,
                    "selected_sheet": eff_sheet,
                    "duplicate_headers": dup_cols,
                    "columns": _schema_columns_for_workbook(mw, headers_override=hdrs),
                }
            )
        return Response(
            {
                "workbook_id": str(mw.id),
                "original_filename": mw.original_filename,
                "selected_sheet": mw.selected_sheet,
                "duplicate_headers": mw.duplicate_headers or [],
                "columns": _schema_columns_for_workbook(mw),
            }
        )


class FieldCategoryListCreateView(APIView):
    permission_classes = [IsFacultyOrAdmin]

    def get(self, request):
        cats = FieldCategory.objects.all()
        return Response(
            {
                "results": [
                    {"id": str(c.id), "name": c.name, "slug": c.slug, "display_order": c.display_order}
                    for c in cats
                ]
            }
        )

    def post(self, request):
        if request.user.role != "ADMIN":
            return Response({"detail": "Administrator permission required."}, status=status.HTTP_403_FORBIDDEN)
        name = str(request.data.get("name", "")).strip()
        if not name:
            return Response({"detail": "Category name is required."}, status=status.HTTP_400_BAD_REQUEST)
        from django.utils.text import slugify
        slug = slugify(name)
        cat, created = FieldCategory.objects.get_or_create(
            slug=slug,
            defaults={"name": name, "display_order": int(request.data.get("display_order", 100))},
        )
        return Response(
            {"id": str(cat.id), "name": cat.name, "slug": cat.slug},
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class CertificateFieldListCreateView(APIView):
    permission_classes = [IsActivePortalUser]

    def get(self, request):
        qs = CertificateField.objects.select_related("category").all()
        include_internal = request.user.role != UserRole.STUDENT
        if request.user.role == UserRole.STUDENT:
            qs = qs.filter(is_enabled=True, visible_to_student=True)
        elif request.user.role == UserRole.FACULTY:
            if not faculty_has_perm(request.user, "can_manage_templates"):
                qs = qs.filter(is_enabled=True)
        return Response({"results": [_serialize_field(f, include_internal=include_internal) for f in qs]})

    def post(self, request):
        if request.user.role != "ADMIN":
            return Response({"detail": "Only administrators can create certificate fields."}, status=status.HTTP_403_FORBIDDEN)
        key = str(request.data.get("key", "")).strip().upper().replace(" ", "_")
        label = str(request.data.get("label", "")).strip() or key.replace("_", " ").title()
        cat_id = request.data.get("category_id")
        if not key:
            return Response({"detail": "Field key is required."}, status=status.HTTP_400_BAD_REQUEST)
        if CertificateField.objects.filter(key=key).exists():
            return Response({"detail": f"Field '{key}' already exists."}, status=status.HTTP_409_CONFLICT)

        cat = FieldCategory.objects.filter(id=cat_id).first() if cat_id else None
        if not cat:
            cat, _ = FieldCategory.objects.get_or_create(
                slug="custom-fields",
                defaults={"name": "Custom Fields", "display_order": 90, "is_system": True},
            )

        f = CertificateField.objects.create(
            key=key,
            label=label,
            category=cat,
            data_type=request.data.get("data_type", "text"),
            source_column=str(request.data.get("source_column", "")).strip(),
            source_sheet=str(request.data.get("source_sheet", "")).strip(),
            default_value=str(request.data.get("default_value", "")),
            missing_behavior=request.data.get("missing_behavior", "error"),
            is_mandatory=bool(request.data.get("is_mandatory", False)),
            is_auto_generated=bool(request.data.get("is_auto_generated", False)),
            is_enabled=bool(request.data.get("is_enabled", True)),
            visible_to_student=bool(request.data.get("visible_to_student", False)),
            visible_to_faculty=bool(request.data.get("visible_to_faculty", True)),
            usable_in_certificate=bool(request.data.get("usable_in_certificate", True)),
            exportable=bool(request.data.get("exportable", True)),
            formatting_json=request.data.get("formatting_json") or {},
        )
        FieldConfigHistory.objects.create(
            field=f, changed_by=request.user, change_summary="Created by administrator", snapshot=_serialize_field(f)
        )
        record_audit(action="certificate_field_created", request=request, target_type="CertificateField", target_id=str(f.id), details={"key": f.key})
        return Response({"field": _serialize_field(f)}, status=status.HTTP_201_CREATED)

    def patch(self, request):
        """Bulk-update Student Dashboard visibility across fields (Admin-only)."""
        if request.user.role != "ADMIN":
            return Response({"detail": "Only administrators can update field visibility."}, status=status.HTTP_403_FORBIDDEN)
        if "visible_to_student" not in request.data:
            return Response({"detail": "visible_to_student is required."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            vis = parse_strict_bool(request.data.get("visible_to_student"), "visible_to_student")
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        qs = CertificateField.objects.all()
        field_ids = request.data.get("field_ids")
        if isinstance(field_ids, list) and field_ids:
            qs = qs.filter(id__in=field_ids)
        updated = qs.update(visible_to_student=vis, updated_at=timezone.now())
        record_audit(
            action="certificate_fields_bulk_student_visibility",
            request=request,
            details={"visible_to_student": vis, "updated_count": updated},
        )
        return Response({"updated_count": updated, "visible_to_student": vis})


class CertificateFieldDetailView(APIView):
    permission_classes = [IsAdminRole]

    def patch(self, request, field_id):
        f = CertificateField.objects.filter(id=field_id).first()
        if not f:
            return Response({"detail": "Field not found."}, status=status.HTTP_404_NOT_FOUND)
        for attr in (
            "key",
            "label",
            "data_type",
            "source_sheet",
            "source_column",
            "default_value",
            "missing_behavior",
            "is_mandatory",
            "is_auto_generated",
            "is_enabled",
            "visible_to_student",
            "visible_to_faculty",
            "usable_in_certificate",
            "exportable",
            "allowed_certificate_type_ids",
            "formatting_json",
        ):
            if attr in request.data:
                val = request.data[attr]
                if attr == "key":
                    val = str(val).strip().upper().replace(" ", "_")
                    if not val:
                        return Response({"detail": "Field key cannot be empty."}, status=status.HTTP_400_BAD_REQUEST)
                    if CertificateField.objects.filter(key=val).exclude(id=f.id).exists():
                        return Response({"detail": f"Field key '{val}' already exists."}, status=status.HTTP_400_BAD_REQUEST)
                setattr(f, attr, val)
        if "category_id" in request.data:
            cat = FieldCategory.objects.filter(id=request.data["category_id"]).first()
            if cat:
                f.category = cat
        f.is_column_missing = False if "source_column" in request.data else f.is_column_missing
        f.save()
        FieldConfigHistory.objects.create(
            field=f, changed_by=request.user, change_summary="Updated field configuration", snapshot=_serialize_field(f)
        )
        record_audit(action="certificate_field_updated", request=request, target_type="CertificateField", target_id=str(f.id), details={"key": f.key})
        return Response({"field": _serialize_field(f)})

    def delete(self, request, field_id):
        f = CertificateField.objects.filter(id=field_id).first()
        if not f:
            return Response({"detail": "Field not found."}, status=status.HTTP_404_NOT_FOUND)
        if f.is_system_standard:
            return Response({"detail": "Standard institutional fields can be disabled, not deleted."}, status=status.HTTP_400_BAD_REQUEST)
        key = f.key
        f.delete()
        record_audit(action="certificate_field_deleted", request=request, target_type="CertificateField", target_id=str(field_id), details={"key": key})
        return Response({"detail": "Field deleted."})


class StudentProfileDetailsView(APIView):
    """Return strictly Admin-approved StudentMasterRecord details for the logged-in student."""

    permission_classes = [IsStudentRole]

    def get(self, request):
        reg_no = request.user.registration_number
        rec_any = StudentMasterRecord.objects.filter(registration_number__iexact=reg_no).first() if reg_no else None
        rec = rec_any if (rec_any and not rec_any.is_archived) else None
        allowed_fields = list(
            CertificateField.objects.filter(is_enabled=True, visible_to_student=True)
            .select_related("category")
            .order_by("category__display_order", "label")
        )
        allowed_keys = {f.key for f in allowed_fields}
        details = []
        if rec:
            for f in allowed_fields:
                val = rec.values_by_field_id.get(str(f.id), "")
                if not val and f.source_column:
                    val = str((rec.raw_columns or {}).get(f.source_column, "") or "")
                if not val and f.key == "STUDENT_NAME":
                    val = rec.full_name
                elif not val and f.key == "REGISTER_NUMBER":
                    val = rec.registration_number
                elif not val and f.key == "DEPARTMENT":
                    val = rec.department
                elif not val and f.key == "STUDENT_EMAIL":
                    val = rec.email
                elif not val and f.key == "BATCH":
                    val = rec.batch_label
                elif not val and f.key == "GRADUATION_YEAR":
                    val = str(rec.graduation_year) if rec.graduation_year else ""
                details.append({"key": f.key, "label": f.label, "category": f.category.name, "value": val})
        return Response(
            {
                "master_record_found": rec is not None,
                "is_archived": bool(rec_any and rec_any.is_archived),
                "visible_field_keys": sorted(allowed_keys),
                "registration_number": rec.registration_number if (rec and "REGISTER_NUMBER" in allowed_keys) else "",
                "full_name": rec.full_name if (rec and "STUDENT_NAME" in allowed_keys) else "",
                "department": rec.department if (rec and "DEPARTMENT" in allowed_keys) else "",
                "email": rec.email if (rec and "STUDENT_EMAIL" in allowed_keys) else "",
                "batch_label": rec.batch_label if (rec and "BATCH" in allowed_keys) else "",
                "graduation_year": rec.graduation_year if (rec and "GRADUATION_YEAR" in allowed_keys) else None,
                "fields": details,
            }
        )


class ExportMasterRecordsView(APIView):
    """Master workbook export is strictly restricted to Administrators only (never Faculty or Students)."""

    permission_classes = [IsActivePortalUser]

    def get(self, request):
        if request.user.role != "ADMIN":
            record_audit(action="unauthorized_export_attempt", request=request, success=False)
            return Response(
                {"detail": "Master workbook export is strictly restricted to Administrators."},
                status=status.HTTP_403_FORBIDDEN,
            )

        include_archived = str(request.query_params.get("include_archived", "")).lower() == "true"
        fields = list(
            CertificateField.objects.filter(is_enabled=True, exportable=True).order_by("category__display_order", "label")
        )
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Exported Records"
        ws.append(["Registration Number", "Student Name", "Department", "Batch", "Graduation Year", "Archived", *[f.label for f in fields]])

        qs = StudentMasterRecord.objects.all() if include_archived else StudentMasterRecord.objects.filter(is_archived=False)
        for rec in qs[:1000]:
            row = [
                _safe_excel_cell(rec.registration_number),
                _safe_excel_cell(rec.full_name),
                _safe_excel_cell(rec.department),
                _safe_excel_cell(rec.batch_label),
                rec.graduation_year or "",
                "Yes" if rec.is_archived else "No",
                *[_safe_excel_cell(rec.values_by_field_id.get(str(f.id), "")) for f in fields],
            ]
            ws.append(row)

        buf = io.BytesIO()
        wb.save(buf)
        record_audit(action="master_records_exported", request=request, details={"field_count": len(fields)})
        resp = HttpResponse(
            buf.getvalue(),
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        resp["Content-Disposition"] = 'attachment; filename="cms_master_export.xlsx"'
        return resp


def _run_verification_batch(
    batch_id: str,
    user_id: str,
    reg_numbers: list[str],
    field_keys: list[str],
    *,
    close_connections: bool = False,
) -> None:
    """Process a bounded batch verification request in chunks (supports 500+ records)."""
    from apps.accounts.models import User

    batch = RecordVerificationBatch.objects.filter(id=batch_id).first()
    user = User.objects.filter(id=user_id).first()
    if not batch or not user:
        return
    batch.status = "PROCESSING"
    batch.save(update_fields=["status"])

    chunk_size = 100
    all_results: list[dict] = []
    matched_count = 0
    missing_count = 0
    error_count = 0
    unavailable = False

    try:
        for i in range(0, len(reg_numbers), chunk_size):
            chunk = reg_numbers[i : i + chunk_size]
            res = fetch_official_records_for_user(user, chunk, field_keys)
            if not res["available"]:
                unavailable = True
                batch.status = "UNAVAILABLE"
                batch.error_message = res.get("error", "Local connector unavailable.")
                batch.completed_at = timezone.now()
                batch.save()
                return

            recs = res.get("records", {})
            missing_set = set(res.get("missing", []))
            for reg in chunk:
                if reg in recs:
                    entry = recs[reg]
                    st = entry.get("status", "FOUND")
                    if st == "FOUND":
                        matched_count += 1
                    else:
                        error_count += 1
                    all_results.append({
                        "register_number": reg,
                        "status": st,
                        "fields": entry.get("fields", {}),
                    })
                elif reg in missing_set:
                    missing_count += 1
                    all_results.append({"register_number": reg, "status": "NOT_FOUND", "fields": {}})

            batch.processed_count = min(len(reg_numbers), i + len(chunk))
            batch.matched_count = matched_count
            batch.missing_count = missing_count
            batch.error_count = error_count
            batch.results_json = all_results
            batch.save(update_fields=["processed_count", "matched_count", "missing_count", "error_count", "results_json"])

        batch.status = "PARTIAL" if (missing_count or error_count) and matched_count else ("COMPLETED" if not unavailable else "UNAVAILABLE")
        batch.completed_at = timezone.now()
        batch.save()
    except Exception as exc:
        batch.status = "FAILED"
        batch.error_message = safe_error_message(exc, "Official record verification batch failed.")
        batch.completed_at = timezone.now()
        batch.save()
    finally:
        if close_connections and connection.vendor != "sqlite":
            close_old_connections()


class FacultyRecordVerificationBatchView(APIView):
    """Individual and bounded batch official-record verification requests for Faculty/Admin."""

    permission_classes = [IsFacultyOrAdmin]

    def get(self, request):
        qs = RecordVerificationBatch.objects.all()
        if request.user.role != UserRole.ADMIN:
            qs = qs.filter(requested_by=request.user)
        return Response({
            "results": [
                {
                    "id": str(b.id),
                    "scope_type": b.scope_type,
                    "department": b.department,
                    "status": b.status,
                    "total_count": b.total_count,
                    "processed_count": b.processed_count,
                    "matched_count": b.matched_count,
                    "missing_count": b.missing_count,
                    "error_count": b.error_count,
                    "error_message": b.error_message,
                    "created_at": b.created_at.isoformat(),
                    "completed_at": b.completed_at.isoformat() if b.completed_at else None,
                }
                for b in qs[:50]
            ]
        })

    def post(self, request):
        scope_type = str(request.data.get("scope_type", "GROUP")).strip().upper()
        cert_type_id = str(request.data.get("certificate_type_id", "")).strip()
        department = str(request.data.get("department", "")).strip()
        raw_regs = request.data.get("register_numbers") or []
        requested_fields = request.data.get("fields") or []
        if not isinstance(raw_regs, list) or not isinstance(requested_fields, list):
            return Response({"detail": "Invalid request payload types."}, status=status.HTTP_400_BAD_REQUEST)

        if request.user.role == UserRole.FACULTY:
            fp = getattr(request.user, "faculty_permissions", None)
            if not fp or not fp.can_request_batch_verification:
                return Response({"detail": "You do not have permission to request batch records."}, status=status.HTTP_403_FORBIDDEN)
            if cert_type_id and fp.allowed_certificate_type_ids and cert_type_id not in [str(x) for x in fp.allowed_certificate_type_ids]:
                return Response({"detail": "Not authorized for this certificate type."}, status=status.HTTP_403_FORBIDDEN)
            allowed_depts_lower = [str(d).strip().casefold() for d in (fp.allowed_departments or []) if str(d).strip()]
            if department and allowed_depts_lower and department.casefold() not in allowed_depts_lower:
                return Response({"detail": "Not authorized for this department."}, status=status.HTTP_403_FORBIDDEN)
        else:
            allowed_depts_lower = []

        cfg = get_connector_config()
        max_batch = cfg.max_batch_size
        if request.user.role == UserRole.FACULTY:
            fp = getattr(request.user, "faculty_permissions", None)
            if fp:
                max_batch = min(max_batch, fp.max_batch_size or max_batch)

        reg_numbers = [str(r).strip() for r in raw_regs if str(r).strip()]
        if scope_type == "DEPARTMENT" and department and not reg_numbers:
            if cfg.is_enabled:
                res = call_local_connector(
                    "POST",
                    "/v1/lookup-department",
                    {
                        "department": department,
                        "allowed_fields": get_permitted_field_keys_for_user(request.user),
                        "page": 1,
                        "page_size": max_batch,
                    },
                )
                if not res["available"]:
                    return Response(
                        {"detail": res.get("error", "Local connector unavailable."), "connector_available": False},
                        status=status.HTTP_503_SERVICE_UNAVAILABLE,
                    )
                dept_rows = res["data"].get("results", [])
                reg_numbers = [r["register_number"] for r in dept_rows]
            else:
                reg_numbers = list(
                    StudentMasterRecord.objects.filter(department__iexact=department)
                    .values_list("registration_number", flat=True)[:max_batch]
                )

        if not reg_numbers:
            return Response({"detail": "Provide at least one register number or a valid department."}, status=status.HTTP_400_BAD_REQUEST)
        if len(reg_numbers) > max_batch:
            return Response(
                {"detail": f"Requested {len(reg_numbers)} records exceeds maximum batch size ({max_batch})."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        if request.user.role == UserRole.FACULTY and allowed_depts_lower:
            reg_lower = [r.casefold() for r in reg_numbers]
            out_of_scope = list(
                StudentMasterRecord.objects.annotate(_reg_l=Lower("registration_number"))
                .filter(_reg_l__in=reg_lower)
                .exclude(department="")
                .annotate(_dept_l=Lower("department"))
                .exclude(_dept_l__in=allowed_depts_lower)
                .values_list("registration_number", flat=True)
            )
            if out_of_scope:
                return Response(
                    {"detail": "Not authorized to verify student records outside your allowed departments."},
                    status=status.HTTP_403_FORBIDDEN,
                )

        permitted_fields = get_permitted_field_keys_for_user(request.user)
        effective_fields = [f for f in requested_fields if f in permitted_fields] if requested_fields else permitted_fields

        batch = RecordVerificationBatch.objects.create(
            requested_by=request.user,
            certificate_type_id=cert_type_id,
            scope_type=scope_type,
            department=department,
            register_numbers_json=reg_numbers,
            requested_fields_json=effective_fields,
            status="PENDING",
            total_count=len(reg_numbers),
        )

        record_audit(
            action="record_verification_batch_requested",
            request=request,
            target_type="RecordVerificationBatch",
            target_id=str(batch.id),
            details={"scope_type": scope_type, "count": len(reg_numbers), "fields": effective_fields},
        )

        if len(reg_numbers) > 100 and not connection.in_atomic_block:
            t = threading.Thread(
                target=_run_verification_batch,
                args=(str(batch.id), str(request.user.id), reg_numbers, effective_fields),
                kwargs={"close_connections": True},
                daemon=True,
            )
            t.start()
            return Response({"batch_id": str(batch.id), "status": "PENDING", "total_count": len(reg_numbers)}, status=status.HTTP_202_ACCEPTED)

        _run_verification_batch(str(batch.id), str(request.user.id), reg_numbers, effective_fields)
        batch.refresh_from_db()
        return Response({
            "batch_id": str(batch.id),
            "status": batch.status,
            "total_count": batch.total_count,
            "processed_count": batch.processed_count,
            "matched_count": batch.matched_count,
            "missing_count": batch.missing_count,
            "error_count": batch.error_count,
            "error_message": batch.error_message,
            "results": batch.results_json,
        })


class FacultyRecordVerificationDetailView(APIView):
    """Poll status and paginated results of a batch verification request."""

    permission_classes = [IsFacultyOrAdmin]

    def get(self, request, batch_id):
        batch = RecordVerificationBatch.objects.filter(id=batch_id).first()
        if not batch:
            return Response({"detail": "Batch not found."}, status=status.HTTP_404_NOT_FOUND)
        if request.user.role != UserRole.ADMIN and batch.requested_by_id != request.user.id:
            return Response({"detail": "Permission denied."}, status=status.HTTP_403_FORBIDDEN)
        page = parse_positive_int(request.query_params.get("page"), 1, min_val=1, max_val=10000)
        page_size = parse_positive_int(request.query_params.get("page_size"), 50, min_val=1, max_val=200)
        all_res = batch.results_json or []
        offset = (page - 1) * page_size
        return Response({
            "batch_id": str(batch.id),
            "status": batch.status,
            "total_count": batch.total_count,
            "processed_count": batch.processed_count,
            "matched_count": batch.matched_count,
            "missing_count": batch.missing_count,
            "error_count": batch.error_count,
            "error_message": batch.error_message,
            "page": page,
            "page_size": page_size,
            "results": all_res[offset : offset + page_size],
        })


class AdminConnectorConfigView(APIView):
    """Administrator controls for the Local Excel Data Connector, devices, and mismatch flags."""

    permission_classes = [IsAdminRole]

    def get(self, request):
        cfg = get_connector_config()
        devices = ConnectorDevice.objects.all().order_by("-created_at")
        flagged = CertificateRequest.objects.select_related("student", "certificate_type", "mismatch_flagged_by").filter(
            mismatch_flagged=True
        )[:50]
        batches = RecordVerificationBatch.objects.select_related("requested_by").all()[:30]
        return Response({
            "config": {
                "is_enabled": cfg.is_enabled,
                "connector_url": cfg.connector_url,
                "max_batch_size": cfg.max_batch_size,
                "require_verification_for_approval": cfg.require_verification_for_approval,
                "last_status": cfg.last_status,
                "last_error": cfg.last_error,
                "last_heartbeat_at": cfg.last_heartbeat_at.isoformat() if cfg.last_heartbeat_at else None,
            },
            "devices": [
                {
                    "id": str(d.id),
                    "name": d.name,
                    "device_id": d.device_id,
                    "is_active": d.is_active,
                    "last_seen_at": d.last_seen_at.isoformat() if d.last_seen_at else None,
                    "created_at": d.created_at.isoformat(),
                }
                for d in devices
            ],
            "flagged_mismatches": [
                {
                    "id": str(r.id),
                    "reference_number": r.reference_number,
                    "student_name": r.student.full_name,
                    "registration_number": r.student.registration_number,
                    "certificate_type": r.certificate_type.name,
                    "reason": r.mismatch_flag_reason,
                    "flagged_by": r.mismatch_flagged_by.full_name if r.mismatch_flagged_by else "",
                    "flagged_at": r.mismatch_flagged_at.isoformat() if r.mismatch_flagged_at else None,
                }
                for r in flagged
            ],
            "recent_batches": [
                {
                    "id": str(b.id),
                    "requested_by": b.requested_by.full_name if b.requested_by else "",
                    "scope_type": b.scope_type,
                    "status": b.status,
                    "total_count": b.total_count,
                    "matched_count": b.matched_count,
                    "missing_count": b.missing_count,
                    "created_at": b.created_at.isoformat(),
                }
                for b in batches
            ],
        })

    def put(self, request):
        cfg = get_connector_config()
        try:
            if "is_enabled" in request.data:
                cfg.is_enabled = parse_strict_bool(request.data["is_enabled"], "is_enabled")
            if "connector_url" in request.data:
                cfg.connector_url = _validate_connector_url(str(request.data["connector_url"]).strip())
            if "max_batch_size" in request.data:
                cfg.max_batch_size = parse_positive_int(request.data["max_batch_size"], cfg.max_batch_size, min_val=1, max_val=5000)
            if "require_verification_for_approval" in request.data:
                cfg.require_verification_for_approval = parse_strict_bool(
                    request.data["require_verification_for_approval"], "require_verification_for_approval"
                )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        if cfg.is_enabled and (not cfg.connector_url or not ConnectorDevice.objects.filter(is_active=True).exists()):
            return Response(
                {
                    "detail": (
                        "Cannot enable Local Connector without a configured Connector URL and at least one "
                        "active registered Connector Device."
                    )
                },
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not cfg.is_enabled:
            cfg.last_status = "DISABLED"
            cfg.last_error = ""
        cfg.save()
        record_audit(
            action="connector_config_updated",
            request=request,
            details={"is_enabled": cfg.is_enabled, "max_batch_size": cfg.max_batch_size},
        )
        return Response({"detail": "Connector configuration updated."})

    def post(self, request):
        action = str(request.data.get("action", "register_device")).strip().lower()
        if action == "test":
            res = call_local_connector("GET", "/health")
            return Response(res, status=status.HTTP_200_OK if res["available"] else status.HTTP_503_SERVICE_UNAVAILABLE)

        name = str(request.data.get("name", "Admin Workstation")).strip()
        device_id = f"dev_{secrets.token_hex(8)}"
        shared_secret = secrets.token_urlsafe(32)
        dev = ConnectorDevice.objects.create(
            name=name,
            device_id=device_id,
            shared_secret_enc=encrypt_text(shared_secret, f"connector:{device_id}"),
            created_by=request.user,
        )
        record_audit(action="connector_device_registered", request=request, target_type="ConnectorDevice", target_id=str(dev.id))
        return Response(
            {
                "device": {"id": str(dev.id), "name": dev.name, "device_id": dev.device_id},
                "shared_secret": shared_secret,
            },
            status=status.HTTP_201_CREATED,
        )


class AdminConnectorDeviceDetailView(APIView):
    permission_classes = [IsAdminRole]

    def delete(self, request, device_id):
        dev = ConnectorDevice.objects.filter(id=device_id).first()
        if not dev:
            return Response({"detail": "Device not found."}, status=status.HTTP_404_NOT_FOUND)
        dev.is_active = False
        dev.save(update_fields=["is_active"])
        record_audit(action="connector_device_revoked", request=request, target_type="ConnectorDevice", target_id=str(dev.id))
        return Response({"detail": "Connector device revoked."})


class MasterRecordFacetsView(APIView):
    """Dynamic institutional facets derived exclusively from Master Data rows (never hardcoded)."""

    permission_classes = [IsFacultyOrAdmin]

    def get(self, request):
        return Response(get_master_record_facets())


class AdminMasterRecordListView(APIView):
    """Search, filter, inspect dependencies, and review student master records (Admin-only)."""

    permission_classes = [IsAdminRole]

    def get(self, request):
        policy = get_retention_policy()
        reg_raw = str(request.query_params.get("reg_nos", "")).strip()
        reg_list = [r.strip() for r in reg_raw.split(",") if r.strip()] if reg_raw else []
        filters = {
            "batch": request.query_params.get("batch", ""),
            "graduation_year": request.query_params.get("graduation_year", ""),
            "department": request.query_params.get("department", ""),
            "status": request.query_params.get("status", "all"),
            "q": request.query_params.get("q", ""),
            "registration_numbers": reg_list,
        }
        qs = filter_master_records(
            StudentMasterRecord.objects.select_related("workbook", "archived_by").all(),
            filters,
        )
        include_deps = str(request.query_params.get("include_dependencies", "true")).lower() == "true"
        page = parse_positive_int(request.query_params.get("page"), 1, min_val=1, max_val=10000)
        page_size = parse_positive_int(request.query_params.get("page_size"), 25, min_val=1, max_val=100)
        total = qs.count()
        offset = (page - 1) * page_size
        items = [
            serialize_master_record(r, policy=policy, include_dependencies=include_deps)
            for r in qs[offset : offset + page_size]
        ]
        return Response(
            {
                "results": items,
                "total": total,
                "page": page,
                "page_size": page_size,
                "facets": get_master_record_facets(),
            }
        )


class AdminMasterDataLifecycleView(APIView):
    """Dry-run preview, archival, restoration, and re-auth-gated permanent deletion of master records."""

    permission_classes = [IsAdminRole]
    parser_classes = [JSONParser]

    def post(self, request):
        operation = str(request.data.get("operation", "archive")).strip().lower()
        try:
            dry_run = parse_strict_bool(request.data.get("dry_run", True), "dry_run")
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        reason = str(request.data.get("reason", "")).strip()
        expected_count = request.data.get("expected_eligible_count")
        confirm_phrase = str(request.data.get("confirm_phrase", "")).strip()
        filters = request.data.get("filters") or {}

        # Normalize comma-separated reg numbers if passed as text
        raw_regs = filters.get("registration_numbers")
        if isinstance(raw_regs, str):
            filters["registration_numbers"] = [r.strip() for r in raw_regs.replace("\n", ",").split(",") if r.strip()]

        if not dry_run and operation == "permanent_delete":
            if not has_recent_reauth(request):
                return Response(
                    {"detail": "Elevated re-authentication is required before permanently deleting master records.", "reauth_required": True},
                    status=status.HTTP_403_FORBIDDEN,
                )
            if confirm_phrase != "PERMANENTLY DELETE":
                return Response(
                    {"detail": "Type exact confirmation phrase 'PERMANENTLY DELETE' to execute permanent deletion."},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        try:
            result = execute_lifecycle_operation(
                filters=filters,
                operation=operation,
                actor=request.user,
                reason=reason,
                dry_run=dry_run,
                expected_eligible_count=int(expected_count) if expected_count not in (None, "") else None,
                request=request,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(result, status=status.HTTP_200_OK)


class AdminRetentionPolicyView(APIView):
    """View and configure institutional master-data retention and archival rules."""

    permission_classes = [IsAdminRole]
    parser_classes = [JSONParser]

    def get(self, request):
        pol = get_retention_policy()
        return Response(
            {
                "retention_years": pol.retention_years,
                "archive_before_delete": pol.archive_before_delete,
                "block_delete_with_pending_requests": pol.block_delete_with_pending_requests,
                "block_delete_with_issued_certificates": pol.block_delete_with_issued_certificates,
                "auto_deactivate_archived_students": pol.auto_deactivate_archived_students,
                "updated_at": pol.updated_at.isoformat(),
            }
        )

    def put(self, request):
        pol = get_retention_policy()
        try:
            if "retention_years" in request.data:
                pol.retention_years = parse_positive_int(request.data["retention_years"], pol.retention_years, min_val=0, max_val=50)
            for bf in (
                "archive_before_delete",
                "block_delete_with_pending_requests",
                "block_delete_with_issued_certificates",
                "auto_deactivate_archived_students",
            ):
                if bf in request.data:
                    setattr(pol, bf, parse_strict_bool(request.data[bf], bf))
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        pol.updated_by = request.user
        pol.save()
        record_audit(
            action="master_data_retention_policy_updated",
            request=request,
            target_type="MasterDataRetentionPolicy",
            target_id=str(pol.id),
            details={"retention_years": pol.retention_years, "archive_before_delete": pol.archive_before_delete},
        )
        return Response(
            {
                "retention_years": pol.retention_years,
                "archive_before_delete": pol.archive_before_delete,
                "block_delete_with_pending_requests": pol.block_delete_with_pending_requests,
                "block_delete_with_issued_certificates": pol.block_delete_with_issued_certificates,
                "auto_deactivate_archived_students": pol.auto_deactivate_archived_students,
                "updated_at": pol.updated_at.isoformat(),
            }
        )


def _serialize_portal_config(cfg) -> dict:
    return {
        "institution_name": cfg.institution_name,
        "institution_code": cfg.institution_code,
        "default_department_code": cfg.default_department_code,
        "default_numbering_pattern": cfg.default_numbering_pattern,
        "privacy_notice_text": cfg.privacy_notice_text,
        "privacy_notice_url": cfg.privacy_notice_url,
        "grievance_officer_name": cfg.grievance_officer_name,
        "grievance_officer_contact": cfg.grievance_officer_contact,
        "minor_consent_note": cfg.minor_consent_note,
        "updated_at": cfg.updated_at.isoformat(),
    }


def _validate_safe_notice_url(raw_url: str) -> str:
    clean = str(raw_url or "").strip()
    if not clean:
        return ""
    if clean.startswith("/") and not clean.startswith("//"):
        return clean[:255]
    lower = clean.lower()
    if lower.startswith("https://") or lower.startswith("http://"):
        return clean[:255]
    raise ValueError("Privacy notice URL must begin with https://, http://, or '/'.")


class PortalConfigurationView(APIView):
    """Database-backed institutional branding, certificate numbering, and privacy notice defaults."""

    permission_classes = [IsActivePortalUser]
    parser_classes = [JSONParser]

    def get(self, request):
        cfg = get_portal_configuration()
        return Response(_serialize_portal_config(cfg))

    def put(self, request):
        if request.user.role != UserRole.ADMIN:
            return Response({"detail": "Administrator permission required."}, status=status.HTTP_403_FORBIDDEN)
        cfg = get_portal_configuration()
        if "institution_name" in request.data and str(request.data["institution_name"]).strip():
            cfg.institution_name = str(request.data["institution_name"]).strip()[:160]
        if "institution_code" in request.data:
            cfg.institution_code = str(request.data["institution_code"]).strip()[:32]
        if "default_department_code" in request.data:
            cfg.default_department_code = str(request.data["default_department_code"]).strip()[:32]
        if "default_numbering_pattern" in request.data and str(request.data["default_numbering_pattern"]).strip():
            cfg.default_numbering_pattern = str(request.data["default_numbering_pattern"]).strip()[:160]
        if "privacy_notice_text" in request.data:
            cfg.privacy_notice_text = str(request.data["privacy_notice_text"] or "").strip()[:2000]
        if "privacy_notice_url" in request.data:
            try:
                cfg.privacy_notice_url = _validate_safe_notice_url(request.data["privacy_notice_url"])
            except ValueError as exc:
                return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        if "grievance_officer_name" in request.data:
            cfg.grievance_officer_name = str(request.data["grievance_officer_name"] or "").strip()[:120]
        if "grievance_officer_contact" in request.data:
            cfg.grievance_officer_contact = str(request.data["grievance_officer_contact"] or "").strip()[:160]
        if "minor_consent_note" in request.data:
            cfg.minor_consent_note = str(request.data["minor_consent_note"] or "").strip()[:255]
        cfg.updated_by = request.user
        cfg.save()
        record_audit(
            action="portal_configuration_updated",
            request=request,
            target_type="PortalConfiguration",
            target_id=str(cfg.id),
            details={"institution_code": cfg.institution_code, "default_department_code": cfg.default_department_code},
        )
        return Response(_serialize_portal_config(cfg))


class AdminWipeOperationalDataView(APIView):
    """Dry-run & re-auth-gated reset wiping operational certificate/master data while preserving Admin & Faculty users."""

    permission_classes = [IsAdminRole]
    parser_classes = [JSONParser]

    def post(self, request):
        try:
            dry_run = parse_strict_bool(request.data.get("dry_run", True), "dry_run")
            wipe_student_accounts = parse_strict_bool(request.data.get("wipe_student_accounts", True), "wipe_student_accounts")
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        confirm_phrase = str(request.data.get("confirm_phrase", "")).strip()
        reason = str(request.data.get("reason", "")).strip()

        backup_dir = Path(settings.PRIVATE_STORAGE_ROOT) / "backups"
        backup_count = (
            sum(1 for p in backup_dir.glob("*.ucbak") if p.is_file())
            if backup_dir.exists()
            else 0
        )
        impact = {
            "master_workbooks": MasterWorkbook.objects.count(),
            "student_master_records": StudentMasterRecord.objects.count(),
            "events": Event.objects.count(),
            "certificate_types": CertificateType.objects.count(),
            "questions": QuestionDefinition.objects.count(),
            "certificate_templates": CertificateTemplate.objects.count(),
            "certificate_requests": CertificateRequest.objects.count(),
            "attachments": RequestAttachment.objects.count(),
            "issued_certificates": IssuedCertificate.objects.count(),
            "background_jobs": BackgroundJob.objects.count(),
            "verification_batches": RecordVerificationBatch.objects.count(),
            "notifications": Notification.objects.count(),
            "custom_fields": CertificateField.objects.count(),
            "certificate_fields": CertificateField.objects.count(),
            "field_history_entries": FieldConfigHistory.objects.count(),
            "student_login_challenges": StudentLoginChallenge.objects.count(),
            "student_accounts": User.objects.filter(role=UserRole.STUDENT).count() if wipe_student_accounts else 0,
        }
        preserved = {
            "admin_users": User.objects.filter(role=UserRole.ADMIN, is_deleted=False).count(),
            "faculty_users": User.objects.filter(role=UserRole.FACULTY, is_deleted=False).count(),
            "faculty_permissions": FacultyPermission.objects.count(),
            "backup_archives": backup_count,
            "student_accounts_kept": 0 if wipe_student_accounts else User.objects.filter(role=UserRole.STUDENT).count(),
            "audit_logs": AuditLog.objects.count(),
        }

        if dry_run:
            return Response(
                {
                    "dry_run": True,
                    "wipe_student_accounts": wipe_student_accounts,
                    "impact": impact,
                    "preserved": preserved,
                }
            )

        if not has_recent_reauth(request):
            return Response(
                {"detail": "Elevated re-authentication is required before wiping operational data.", "reauth_required": True},
                status=status.HTTP_403_FORBIDDEN,
            )
        if confirm_phrase != "WIPE ALL DATA":
            return Response(
                {"detail": "Type the exact confirmation phrase 'WIPE ALL DATA' to execute the reset."},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if not reason:
            return Response(
                {"detail": "Please provide an audit trail reason before wiping operational data."},
                status=status.HTTP_400_BAD_REQUEST,
            )

        storage_items: list[tuple[str, str, str]] = []
        cleanup_jobs: list[BackgroundJob] = []

        with transaction.atomic():
            for ic in IssuedCertificate.objects.exclude(storage_name="").values_list("id", "storage_name"):
                storage_items.append((f"issued/{ic[1]}", "IssuedCertificate", str(ic[0])))
            for att in RequestAttachment.objects.exclude(storage_name="").values_list("id", "storage_name"):
                storage_items.append((f"attachments/{att[1]}", "RequestAttachment", str(att[0])))
            for tpl in CertificateTemplate.objects.exclude(storage_name="").values_list("id", "storage_name"):
                storage_items.append((f"templates/{tpl[1]}", "CertificateTemplate", str(tpl[0])))
            for wb in MasterWorkbook.objects.exclude(encrypted_storage_name="").values_list("id", "encrypted_storage_name"):
                storage_items.append((f"workbooks/{wb[1]}", "MasterWorkbook", str(wb[0])))

            IssuedCertificate.objects.all().delete()
            BackgroundJob.objects.all().delete()
            RecordVerificationBatch.objects.all().delete()
            RequestAttachment.objects.all().delete()
            CertificateRequest.objects.all().delete()
            QuestionDefinition.objects.all().delete()
            CertificateType.objects.all().delete()
            Event.objects.all().delete()
            CertificateTemplate.objects.all().delete()
            StudentMasterRecord.objects.all().delete()
            MasterWorkbook.objects.all().delete()
            FieldConfigHistory.objects.all().delete()
            CertificateField.objects.all().delete()
            FieldCategory.objects.all().delete()
            Notification.objects.all().delete()
            StudentLoginChallenge.objects.all().delete()

            if wipe_student_accounts:
                stu_ids = list(User.objects.filter(role=UserRole.STUDENT).values_list("id", flat=True))
                if stu_ids:
                    UserSession.objects.filter(user_id__in=stu_ids).delete()
                    User.objects.filter(id__in=stu_ids).delete()

            for rel_path, src_type, src_id in storage_items:
                cleanup_jobs.append(
                    BackgroundJob.objects.create(
                        job_type="STORAGE_DELETE",
                        status=JobStatus.QUEUED,
                        idempotency_key=f"storage-delete:wipe:{src_type}:{src_id}:{secrets.token_hex(4)}",
                        total_items=1,
                        max_attempts=5,
                        payload_json={
                            "relative_path": rel_path,
                            "source": src_type,
                            "source_id": src_id,
                        },
                        created_by=request.user,
                    )
                )

        storage_deleted = 0
        storage_pending = 0
        for job in cleanup_jobs:
            execute_job(str(job.id), worker_id="inline-wipe-cleanup")
            job.refresh_from_db()
            if job.status == JobStatus.COMPLETED:
                storage_deleted += 1
            else:
                storage_pending += 1

        record_audit(
            action="admin_wipe_all_data_except_users",
            request=request,
            target_type="System",
            target_id="operational_data",
            details={
                "reason": reason,
                "wipe_student_accounts": wipe_student_accounts,
                "wiped": impact,
                "preserved": preserved,
                "storage_deleted": storage_deleted,
                "storage_retry_pending": storage_pending,
            },
        )
        return Response(
            {
                "wiped": impact,
                "preserved": preserved,
                "storage_deleted": storage_deleted,
                "storage_retry_pending": storage_pending,
                "detail": (
                    "All operational certificate and master dataset records have been wiped. "
                    f"Preserved {preserved['admin_users']} administrator and {preserved['faculty_users']} faculty accounts."
                    + (
                        f" ({storage_pending} private storage object(s) queued for automatic background retry.)"
                        if storage_pending
                        else ""
                    )
                ),
            },
            status=status.HTTP_200_OK,
        )
