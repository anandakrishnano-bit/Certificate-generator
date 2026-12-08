"""Master workbook encryption metadata, dynamic field categories, CertificateField registry, and student records."""

from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models


class MasterWorkbook(models.Model):
    """Metadata for an AES-256-GCM envelope-encrypted master Excel workbook stored outside web root."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    original_filename = models.CharField(max_length=255)
    encrypted_storage_name = models.CharField(max_length=255)  # Random UUID filename in PRIVATE_STORAGE_ROOT/workbooks
    sha256_plaintext = models.CharField(max_length=64)
    sheet_names = models.JSONField(default=list)
    selected_sheet = models.CharField(max_length=128, blank=True, default="")
    detected_headers = models.JSONField(default=list)
    total_rows = models.PositiveIntegerField(default=0)
    valid_rows = models.PositiveIntegerField(default=0)
    duplicate_rows = models.PositiveIntegerField(default=0)
    missing_field_rows = models.PositiveIntegerField(default=0)
    import_issues = models.JSONField(default=list)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)
    is_active = models.BooleanField(default=True)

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
    values_by_field_id = models.JSONField(default=dict, blank=True)  # {str(field.id): value}
    raw_columns = models.JSONField(default=dict, blank=True)
    row_number = models.PositiveIntegerField(null=True, blank=True)
    is_valid = models.BooleanField(default=True)
    import_issues = models.JSONField(default=list, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["registration_number"]
