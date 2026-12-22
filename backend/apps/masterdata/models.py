"""Master workbook encryption metadata, dynamic field categories, CertificateField registry, and student records."""

from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models


class WorkbookImportStatus(models.TextChoices):
    UPLOADED = "UPLOADED", "Uploaded (Pending Import)"
    IMPORTED = "IMPORTED", "Imported Active"
    PARTIAL = "PARTIAL", "Imported With Issues"
    FAILED = "FAILED", "Import Failed"
    SOFT_DELETED = "SOFT_DELETED", "Soft Deleted (Recoverable)"


class MasterWorkbook(models.Model):
    """Metadata for an AES-256-GCM envelope-encrypted master Excel workbook stored outside web root."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    original_filename = models.CharField(max_length=255)
    encrypted_storage_name = models.CharField(max_length=255)  # Random UUID filename in PRIVATE_STORAGE_ROOT/workbooks
    sha256_plaintext = models.CharField(max_length=64)
    sheet_names = models.JSONField(default=list)
    selected_sheet = models.CharField(max_length=128, blank=True, default="")
    detected_headers = models.JSONField(default=list)
    duplicate_headers = models.JSONField(default=list, blank=True)
    total_rows = models.PositiveIntegerField(default=0)
    valid_rows = models.PositiveIntegerField(default=0)
    duplicate_rows = models.PositiveIntegerField(default=0)
    missing_field_rows = models.PositiveIntegerField(default=0)
    import_issues = models.JSONField(default=list)
    import_status = models.CharField(
        max_length=24, choices=WorkbookImportStatus.choices, default=WorkbookImportStatus.UPLOADED, db_index=True
    )
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)
    is_active = models.BooleanField(default=True)
    is_deleted = models.BooleanField(default=False, db_index=True)
    deleted_at = models.DateTimeField(null=True, blank=True)
    deleted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="deleted_workbooks"
    )
    delete_reason = models.CharField(max_length=255, blank=True, default="")

    class Meta:
        ordering = ["-uploaded_at"]


class FieldCategory(models.Model):
    """Dynamic field categories (Student Info, Academic, Event, Custom Fields, etc.)."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=100, unique=True)
    slug = models.SlugField(max_length=100, unique=True)
    display_order = models.PositiveIntegerField(default=100)
    is_system = models.BooleanField(default=False)

    class Meta:
        ordering = ["display_order", "name"]


class FieldDataType(models.TextChoices):
    TEXT = "text", "Text"
    NUMBER = "number", "Number"
    DECIMAL = "decimal", "Decimal"
    DATE = "date", "Date"
    BOOLEAN = "boolean", "Yes/No"
    CURRENCY = "currency", "Currency"
    LONG_TEXT = "long_text", "Long Text"
    EMAIL = "email", "Email"
    REGISTER_NUMBER = "register_number", "Registration Number"
    GENERATED_ID = "generated_id", "Generated Identifier"


class MissingValueBehavior(models.TextChoices):
    ERROR = "error", "Prevent Generation & Report Error"
    DEFAULT = "default", "Use Configured Default Value"
    BLANK = "blank", "Leave Blank (Explicitly Permitted)"


class CertificateField(models.Model):
    """Administrator-controlled placeholder & Excel column field with stable UUID identity."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    key = models.CharField(max_length=80, unique=True, db_index=True)  # e.g. STUDENT_NAME, INDUSTRIAL_TRAINING_HOURS
    label = models.CharField(max_length=140)
    category = models.ForeignKey(FieldCategory, on_delete=models.PROTECT, related_name="fields")
    data_type = models.CharField(max_length=24, choices=FieldDataType.choices, default=FieldDataType.TEXT)

    source_workbook = models.ForeignKey(
        MasterWorkbook, on_delete=models.SET_NULL, null=True, blank=True, related_name="mapped_fields"
    )
    source_sheet = models.CharField(max_length=128, blank=True, default="")
    source_column = models.CharField(max_length=160, blank=True, default="")
    previous_column_names = models.JSONField(default=list, blank=True)

    default_value = models.CharField(max_length=255, blank=True, default="")
    missing_behavior = models.CharField(
        max_length=16, choices=MissingValueBehavior.choices, default=MissingValueBehavior.ERROR
    )
    is_mandatory = models.BooleanField(default=False)
    is_auto_generated = models.BooleanField(default=False)
    is_enabled = models.BooleanField(default=True)
    is_column_missing = models.BooleanField(default=False)
    is_system_standard = models.BooleanField(default=False)

    # Role & visibility security (new custom fields default to Admin-only until explicitly enabled)
    visible_to_student = models.BooleanField(default=False)
    visible_to_faculty = models.BooleanField(default=False)
    usable_in_certificate = models.BooleanField(default=True)
    exportable = models.BooleanField(default=False)
    allowed_certificate_type_ids = models.JSONField(default=list, blank=True)

    formatting_json = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["category__display_order", "label"]


class FieldConfigHistory(models.Model):
    """Historical audit trail of CertificateField configuration and column mapping changes."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    field = models.ForeignKey(CertificateField, on_delete=models.CASCADE, related_name="history")
    changed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    change_summary = models.CharField(max_length=255)
    snapshot = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class StudentMasterRecord(models.Model):
    """Operational student master record synchronized from encrypted Excel workbooks."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    workbook = models.ForeignKey(MasterWorkbook, on_delete=models.SET_NULL, null=True, blank=True)
    registration_number = models.CharField(max_length=64, unique=True, db_index=True)
    full_name = models.CharField(max_length=200, db_index=True)
    department = models.CharField(max_length=120, blank=True, default="", db_index=True)
    email = models.EmailField(blank=True, default="")
    batch_label = models.CharField(max_length=64, blank=True, default="", db_index=True)
    graduation_year = models.PositiveIntegerField(null=True, blank=True, db_index=True)
    values_by_field_id = models.JSONField(default=dict, blank=True)  # {str(field.id): value}
    raw_columns = models.JSONField(default=dict, blank=True)
    row_number = models.PositiveIntegerField(null=True, blank=True)
    is_valid = models.BooleanField(default=True)
    import_issues = models.JSONField(default=list, blank=True)
    is_archived = models.BooleanField(default=False, db_index=True)
    dataset_archived = models.BooleanField(default=False, db_index=True)
    archived_at = models.DateTimeField(null=True, blank=True)
    archived_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="archived_master_records",
    )
    archive_reason = models.CharField(max_length=255, blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["registration_number"]
        indexes = [
            models.Index(fields=["department", "registration_number"]),
            models.Index(fields=["graduation_year", "department"]),
            models.Index(fields=["is_archived", "batch_label"]),
        ]


class MasterDataRetentionPolicy(models.Model):
    """Configurable institutional retention and lifecycle policy for student master records."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    retention_years = models.PositiveIntegerField(default=5)
    archive_before_delete = models.BooleanField(default=True)
    block_delete_with_pending_requests = models.BooleanField(default=True)
    block_delete_with_issued_certificates = models.BooleanField(default=True)
    auto_deactivate_archived_students = models.BooleanField(default=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True
    )
    updated_at = models.DateTimeField(auto_now=True)


class PortalConfiguration(models.Model):
    """Database-backed institutional configuration so no organization prefix/department is hardcoded."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    institution_name = models.CharField(max_length=160, default="University Certificate Portal")
    institution_code = models.CharField(max_length=32, blank=True, default="")
    default_department_code = models.CharField(max_length=32, blank=True, default="")
    default_numbering_pattern = models.CharField(
        max_length=160, default="{prefix}/{department}/{event_code}/{year} {serial}"
    )
    privacy_notice_text = models.TextField(blank=True, default="")
    privacy_notice_url = models.CharField(max_length=255, blank=True, default="")
    grievance_officer_name = models.CharField(max_length=120, blank=True, default="")
    grievance_officer_contact = models.CharField(max_length=160, blank=True, default="")
    minor_consent_note = models.CharField(max_length=255, blank=True, default="")
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True
    )
    updated_at = models.DateTimeField(auto_now=True)


class LocalConnectorConfig(models.Model):
    """Singleton configuration for the Administrator's local master-Excel data connector."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    is_enabled = models.BooleanField(default=False)
    connector_url = models.CharField(max_length=255, blank=True, default="")
    max_batch_size = models.PositiveIntegerField(default=500)
    require_verification_for_approval = models.BooleanField(default=False)
    last_heartbeat_at = models.DateTimeField(null=True, blank=True)
    last_status = models.CharField(max_length=32, default="DISCONNECTED")
    last_error = models.TextField(blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)


class ConnectorDevice(models.Model):
    """Authenticated administrator local connector device identity."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120)
    device_id = models.CharField(max_length=64, unique=True, db_index=True)
    shared_secret_enc = models.TextField()
    is_active = models.BooleanField(default=True, db_index=True)
    last_seen_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    created_at = models.DateTimeField(auto_now_add=True)


class RecordVerificationBatch(models.Model):
    """Bounded, audited individual or batch record verification request."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="verification_batches"
    )
    certificate_type_id = models.CharField(max_length=64, blank=True, default="")
    scope_type = models.CharField(max_length=24, default="GROUP")  # SINGLE, GROUP, BATCH, DEPARTMENT
    department = models.CharField(max_length=120, blank=True, default="")
    register_numbers_json = models.JSONField(default=list, blank=True)
    requested_fields_json = models.JSONField(default=list, blank=True)
    status = models.CharField(max_length=24, default="PENDING", db_index=True)
    total_count = models.PositiveIntegerField(default=0)
    processed_count = models.PositiveIntegerField(default=0)
    matched_count = models.PositiveIntegerField(default=0)
    mismatch_count = models.PositiveIntegerField(default=0)
    missing_count = models.PositiveIntegerField(default=0)
    error_count = models.PositiveIntegerField(default=0)
    results_json = models.JSONField(default=list, blank=True)
    error_message = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]
