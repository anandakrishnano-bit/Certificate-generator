"""User, granular FacultyPermission, PasswordResetToken, and LoginAttempt models."""

from __future__ import annotations

import uuid

from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils import timezone


class UserRole(models.TextChoices):
    STUDENT = "STUDENT", "Student"
    FACULTY = "FACULTY", "Faculty"
    ADMIN = "ADMIN", "Administrator"


class User(AbstractUser):
    """Institutional user supporting Student, Faculty, and Administrator roles."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    role = models.CharField(max_length=16, choices=UserRole.choices, default=UserRole.STUDENT, db_index=True)
    registration_number = models.CharField(max_length=64, blank=True, default="", db_index=True)
    full_name = models.CharField(max_length=160, blank=True, default="")
    department = models.CharField(max_length=120, blank=True, default="")
    is_suspended = models.BooleanField(default=False)
    must_change_password = models.BooleanField(default=False)

    # MFA (TOTP) for Faculty & Admin
    mfa_enabled = models.BooleanField(default=False)
    mfa_secret_enc = models.TextField(blank=True, default="")

    # Progressive lockout
    failed_login_attempts = models.PositiveIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)

    # Soft deletion & contact
    is_deleted = models.BooleanField(default=False, db_index=True)
    deleted_at = models.DateTimeField(null=True, blank=True)
    deleted_by = models.ForeignKey(
        "self", on_delete=models.SET_NULL, null=True, blank=True, related_name="deleted_users"
    )
    mobile_number = models.CharField(max_length=32, blank=True, default="")

    class Meta:
        indexes = [
            models.Index(fields=["role", "is_active", "is_deleted"]),
        ]

    def is_locked_out(self) -> bool:
        return bool(self.locked_until and self.locked_until > timezone.now())

    def can_authenticate_portal(self) -> bool:
        return self.is_active and not self.is_suspended and not self.is_deleted


class FacultyPermission(models.Model):
    """Fine-grained server-enforced permissions for a Faculty account."""

    faculty = models.OneToOneField(User, on_delete=models.CASCADE, related_name="faculty_permissions")
    can_view_requests = models.BooleanField(default=True)
    can_approve = models.BooleanField(default=False)
    can_reject = models.BooleanField(default=False)
    can_request_info = models.BooleanField(default=True)
    can_edit_student_info = models.BooleanField(default=False)
    can_generate_certificates = models.BooleanField(default=False)
    can_manage_templates = models.BooleanField(default=False)
    can_manage_questions = models.BooleanField(default=False)
    can_export_records = models.BooleanField(default=False)

    # Empty list = all assigned/active certificate types; non-empty = restricted to listed UUID strings
    allowed_certificate_type_ids = models.JSONField(default=list, blank=True)
    allowed_event_ids = models.JSONField(default=list, blank=True)
    allowed_departments = models.JSONField(default=list, blank=True)
    allowed_batches = models.JSONField(default=list, blank=True)
    allowed_view_field_keys = models.JSONField(default=list, blank=True)
    max_batch_size = models.PositiveIntegerField(default=100)
    can_request_batch_verification = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)


class PasswordResetToken(models.Model):
    """Single-use hashed password reset token with short expiration."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="reset_tokens")
    token_hash = models.CharField(max_length=128, unique=True)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def is_valid(self) -> bool:
        return self.used_at is None and self.expires_at > timezone.now()


class LoginAttempt(models.Model):
    """Tracks recent login attempts for IP/identifier rate limiting."""

    identifier = models.CharField(max_length=128, db_index=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True, db_index=True)
    succeeded = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)


class TOTPBackupCode(models.Model):
    """Single-use hashed recovery code for Faculty/Administrator MFA recovery."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="mfa_backup_codes")
    code_hash = models.CharField(max_length=255)
    used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class UserSession(models.Model):
    """Tracks active portal sessions for revocation by Administrator or user."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="tracked_sessions")
    session_key = models.CharField(max_length=64, unique=True, db_index=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=255, blank=True, default="")
    is_revoked = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    last_seen_at = models.DateTimeField(auto_now=True)


class PasswordResetRequestStatus(models.TextChoices):
    PENDING = "PENDING", "Pending Administrator Review"
    APPROVED = "APPROVED", "Approved"
    REJECTED = "REJECTED", "Rejected"
    COMPLETED = "COMPLETED", "Completed"


class PasswordResetRequest(models.Model):
    """Administrator-reviewed password reset request for Faculty/Portal accounts."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    user = models.ForeignKey(
        User, on_delete=models.CASCADE, null=True, blank=True, related_name="password_reset_requests"
    )
    requested_identifier = models.CharField(max_length=160)
    status = models.CharField(
        max_length=16,
        choices=PasswordResetRequestStatus.choices,
        default=PasswordResetRequestStatus.PENDING,
        db_index=True,
    )
    reviewed_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="reviewed_reset_requests"
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    rejection_reason = models.TextField(blank=True, default="")
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]


class StudentLoginChallenge(models.Model):
    """Short-lived, single-use OTP challenge for password-free student login verification."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    registration_number = models.CharField(max_length=64, db_index=True)
    full_name = models.CharField(max_length=200)
    code_hash = models.CharField(max_length=128)
    delivery_channel = models.CharField(max_length=32, default="email")
    masked_destination = models.CharField(max_length=160, blank=True, default="")
    attempts = models.PositiveIntegerField(default=0)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def is_valid(self) -> bool:
        return self.used_at is None and self.expires_at > timezone.now() and self.attempts < 5


class StudentActivationCode(models.Model):
    """Administrator-issued single-use activation code for password-free student verification."""

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    registration_number = models.CharField(max_length=64, db_index=True)
    code_hash = models.CharField(max_length=128)
    issued_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name="issued_activation_codes")
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def is_valid(self) -> bool:
        return self.used_at is None and self.expires_at > timezone.now()

