"""Master Excel upload, dynamic Certificate Fields registry, and controlled export endpoints."""

from __future__ import annotations

import io

import openpyxl
from django.http import HttpResponse
from rest_framework import status
from rest_framework.parsers import MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.permissions import IsActivePortalUser, IsAdminRole, faculty_has_perm
from apps.audit.services import record_audit
from apps.masterdata.excel_engine import (
    ensure_default_categories_and_fields,
    import_and_discover_fields,
    store_encrypted_workbook,
)
from apps.masterdata.models import (
    CertificateField,
    FieldCategory,
    FieldConfigHistory,
    MasterWorkbook,
    StudentMasterRecord,
)


def _serialize_field(f: CertificateField) -> dict:
    return {
        "id": str(f.id),
        "key": f.key,
        "label": f.label,
        "category_id": str(f.category_id),
        "category_name": f.category.name,
        "data_type": f.data_type,
        "source_workbook_id": str(f.source_workbook_id) if f.source_workbook_id else None,
        "source_sheet": f.source_sheet,
        "source_column": f.source_column,
        "previous_column_names": f.previous_column_names,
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


class AdminWorkbookListUploadView(APIView):
    permission_classes = [IsAdminRole]
    parser_classes = [MultiPartParser]

    def get(self, request):
        wbs = MasterWorkbook.objects.all()[:20]
        return Response(
            {
                "results": [
                    {
                        "id": str(w.id),
                        "original_filename": w.original_filename,
                        "sheet_names": w.sheet_names,
                        "selected_sheet": w.selected_sheet,
                        "detected_headers": w.detected_headers,
                        "total_rows": w.total_rows,
                        "valid_rows": w.valid_rows,
                        "duplicate_rows": w.duplicate_rows,
                        "missing_field_rows": w.missing_field_rows,
                        "uploaded_at": w.uploaded_at.isoformat(),
                    }
                    for w in wbs
                ]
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
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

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
        try:
            summary = import_and_discover_fields(
                mw,
                sheet_name=sheet_name,
                column_overrides=column_overrides,
                actor=request.user,
                workbook_password=wb_password,
            )
        except Exception as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)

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


class FieldCategoryListCreateView(APIView):
    permission_classes = [IsActivePortalUser]

    def get(self, request):
        ensure_default_categories_and_fields()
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
        ensure_default_categories_and_fields()
        qs = CertificateField.objects.select_related("category").all()
        # Role-based filtering: students & ordinary faculty never see Admin-restricted fields!
        if request.user.role == "STUDENT":
            qs = qs.filter(is_enabled=True, visible_to_student=True)
        elif request.user.role == "FACULTY":
            if not faculty_has_perm(request.user, "can_manage_templates"):
                qs = qs.filter(is_enabled=True, visible_to_faculty=True)
        return Response({"results": [_serialize_field(f) for f in qs]})

    def post(self, request):
        if request.user.role != "ADMIN":
            return Response({"detail": "Only administrators can create certificate fields."}, status=status.HTTP_403_FORBIDDEN)
        ensure_default_categories_and_fields()
        key = str(request.data.get("key", "")).strip().upper().replace(" ", "_")
        label = str(request.data.get("label", "")).strip() or key.replace("_", " ").title()
        cat_id = request.data.get("category_id")
        if not key:
            return Response({"detail": "Field key is required."}, status=status.HTTP_400_BAD_REQUEST)
        if CertificateField.objects.filter(key=key).exists():
            return Response({"detail": f"Field '{key}' already exists."}, status=status.HTTP_409_CONFLICT)

        cat = FieldCategory.objects.filter(id=cat_id).first() if cat_id else FieldCategory.objects.get(slug="custom-fields")
        if not cat:
            cat = FieldCategory.objects.get(slug="custom-fields")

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
            visible_to_faculty=bool(request.data.get("visible_to_faculty", False)),
            usable_in_certificate=bool(request.data.get("usable_in_certificate", True)),
            exportable=bool(request.data.get("exportable", False)),
            formatting_json=request.data.get("formatting_json") or {},
        )
        FieldConfigHistory.objects.create(
            field=f, changed_by=request.user, change_summary="Created by administrator", snapshot=_serialize_field(f)
        )
        record_audit(action="certificate_field_created", request=request, target_type="CertificateField", target_id=str(f.id), details={"key": f.key})
        return Response({"field": _serialize_field(f)}, status=status.HTTP_201_CREATED)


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
    """Return role-filtered StudentMasterRecord details for the logged-in student."""

    permission_classes = [IsActivePortalUser]

    def get(self, request):
        reg_no = request.user.registration_number
        rec = StudentMasterRecord.objects.filter(registration_number__iexact=reg_no).first() if reg_no else None
        allowed_fields = CertificateField.objects.filter(is_enabled=True, visible_to_student=True).select_related("category")
        details = []
        if rec:
            for f in allowed_fields:
                val = rec.values_by_field_id.get(str(f.id), "")
                if not val and f.key == "STUDENT_NAME":
                    val = rec.full_name
                elif not val and f.key == "REGISTER_NUMBER":
                    val = rec.registration_number
                elif not val and f.key == "DEPARTMENT":
                    val = rec.department
                elif not val and f.key == "STUDENT_EMAIL":
                    val = rec.email
                details.append({"key": f.key, "label": f.label, "category": f.category.name, "value": val})
        return Response(
            {
                "registration_number": reg_no,
                "full_name": rec.full_name if rec else request.user.full_name,
                "department": rec.department if rec else request.user.department,
                "email": rec.email if rec else request.user.email,
                "fields": details,
            }
        )


class ExportMasterRecordsView(APIView):
    """Controlled Excel export restricted to Admin or explicitly permitted Faculty (never Students)."""

    permission_classes = [IsActivePortalUser]

    def get(self, request):
        if request.user.role != "ADMIN" and not faculty_has_perm(request.user, "can_export_records"):
            record_audit(action="unauthorized_export_attempt", request=request, success=False)
            return Response({"detail": "You do not have permission to export master records."}, status=status.HTTP_403_FORBIDDEN)

        fields = list(
            CertificateField.objects.filter(is_enabled=True, exportable=True).order_by("category__display_order", "label")
        )
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Exported Records"
        ws.append(["Registration Number", "Student Name", "Department", *[f.label for f in fields]])

        for rec in StudentMasterRecord.objects.all()[:5000]:
            row = [
                rec.registration_number,
                rec.full_name,
                rec.department,
                *[rec.values_by_field_id.get(str(f.id), "") for f in fields],
            ]
            ws.append(row)

        buf = io.BytesIO()
        wb.save(buf)
        record_audit(action="master_records_exported", request=request, details={"field_count": len(fields)})
        resp = HttpResponse(
            buf.getvalue(),
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        resp["Content-Disposition"] = 'attachment; filename="unicert_master_export.xlsx"'
        return resp
