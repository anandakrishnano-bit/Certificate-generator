"""Models for Events, CertificateTypes, Questions, Requests, Templates, and IssuedCertificates."""

from __future__ import annotations

import uuid

from django.conf import settings
from django.db import models


class Event(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=200)
    department = models.CharField(max_length=120, blank=True, default="")
    start_date = models.DateField(null=True, blank=True)
    end_date = models.DateField(null=True, blank=True)
    assigned_faculty = models.ManyToManyField(
        settings.AUTH_USER_MODEL, blank=True, related_name="assigned_events"
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]


class CertificateTemplate(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=160)
    original_filename = models.CharField(max_length=255)
    storage_name = models.CharField(max_length=255)  # Random UUID in PRIVATE_STORAGE_ROOT/templates
    page_count = models.PositiveIntegerField(default=1)
    page_width_pt = models.FloatField(default=841.89)
    page_height_pt = models.FloatField(default=595.28)
    is_outlined_or_image = models.BooleanField(default=False)
    detection_warnings = models.JSONField(default=list, blank=True)
    placeholders_json = models.JSONField(default=list, blank=True)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]


class CertificateType(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=180)
    category = models.CharField(max_length=80, default="Participation")
    description = models.TextField(blank=True, default="")
    event = models.ForeignKey(Event, on_delete=models.SET_NULL, null=True, blank=True, related_name="certificate_types")
    template = models.ForeignKey(
        CertificateTemplate, on_delete=models.SET_NULL, null=True, blank=True, related_name="certificate_types"
    )
    allowed_departments = models.JSONField(default=list, blank=True)  # empty = all departments
    available_from = models.DateField(null=True, blank=True)
    available_until = models.DateField(null=True, blank=True)
    is_enabled = models.BooleanField(default=True)
    assigned_faculty = models.ManyToManyField(
        settings.AUTH_USER_MODEL, blank=True, related_name="assigned_certificate_types"
    )
    eligibility_rules_json = models.JSONField(default=dict, blank=True)
    numbering_config_json = models.JSONField(
        default=dict,
        blank=True,
    )
    question_version = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]


class AnswerType(models.TextChoices):
    YES_NO = "yes_no", "Yes / No"
    MCQ = "mcq", "Multiple Choice"
    TEXT = "text", "Text Response"
    DATE = "date", "Date"
    FILE_UPLOAD = "file_upload", "Supporting Document"


class QuestionDefinition(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    certificate_type = models.ForeignKey(CertificateType, on_delete=models.CASCADE, related_name="questions")
    version = models.PositiveIntegerField(default=1, db_index=True)
    order = models.PositiveIntegerField(default=1)
    question_text = models.TextField()
    answer_type = models.CharField(max_length=24, choices=AnswerType.choices, default=AnswerType.YES_NO)
    options_json = models.JSONField(default=list, blank=True)
    is_required = models.BooleanField(default=True)
    requires_document = models.BooleanField(default=False)
    conditional_rule_json = models.JSONField(default=dict, blank=True)
    eligibility_rule_json = models.JSONField(default=dict, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["order", "id"]


class RequestStatus(models.TextChoices):
    SUBMITTED = "SUBMITTED", "Pending Faculty Review"
    UNDER_REVIEW = "UNDER_REVIEW", "Under Review"
    ADDITIONAL_INFO_REQUIRED = "ADDITIONAL_INFO_REQUIRED", "Additional Information Required"
    APPROVED = "APPROVED", "Approved"
    REJECTED = "REJECTED", "Rejected"
    GENERATION_PENDING = "GENERATION_PENDING", "Certificate Generation Pending"
    ISSUED = "ISSUED", "Certificate Issued"


class CertificateRequest(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    reference_number = models.CharField(max_length=40, unique=True, db_index=True)
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="certificate_requests")
    certificate_type = models.ForeignKey(CertificateType, on_delete=models.PROTECT, related_name="requests")
    status = models.CharField(max_length=32, choices=RequestStatus.choices, default=RequestStatus.SUBMITTED, db_index=True)
    question_version = models.PositiveIntegerField(default=1)
    answers_json = models.JSONField(default=list, blank=True)
    eligibility_passed = models.BooleanField(default=True)
    eligibility_flags = models.JSONField(default=list, blank=True)
    faculty_comments = models.TextField(blank=True, default="")
    rejection_reason = models.TextField(blank=True, default="")
    internal_notes = models.TextField(blank=True, default="")
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="reviewed_requests"
    )
    revision_history_json = models.JSONField(default=list, blank=True)
    submitted_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-submitted_at"]


class RequestAttachment(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    request = models.ForeignKey(CertificateRequest, on_delete=models.CASCADE, related_name="attachments")
    original_filename = models.CharField(max_length=255)
    storage_name = models.CharField(max_length=255)
    content_type = models.CharField(max_length=120)
    size_bytes = models.PositiveIntegerField(default=0)
    uploaded_at = models.DateTimeField(auto_now_add=True)


class IssuedCertificate(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    request = models.OneToOneField(CertificateRequest, on_delete=models.CASCADE, related_name="issued_certificate")
    student = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="issued_certificates")
    certificate_type = models.ForeignKey(CertificateType, on_delete=models.PROTECT, related_name="issued_certificates")
    certificate_number = models.CharField(max_length=120, unique=True, db_index=True)
    serial_number = models.PositiveIntegerField(db_index=True)
    storage_name = models.CharField(max_length=255)  # Encrypted .pdf.enc outside web root
    chosen_font_sizes_json = models.JSONField(default=dict, blank=True)
    verification_passed = models.BooleanField(default=True)
    issued_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name="certificates_issued")
    issued_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-issued_at"]


class BackgroundJob(models.Model):
    """Server-side background job state for batch PDF generation & large imports."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    job_type = models.CharField(max_length=64)
    status = models.CharField(max_length=24, default="QUEUED", db_index=True)
    total_items = models.PositiveIntegerField(default=0)
    processed_items = models.PositiveIntegerField(default=0)
    result_json = models.JSONField(default=dict, blank=True)
    error = models.TextField(blank=True, default="")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

