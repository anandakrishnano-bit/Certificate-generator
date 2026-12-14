"""Automated testing settings (isolated temp SQLite, ephemeral keys)."""

from __future__ import annotations

import base64
import os
import tempfile
from pathlib import Path

from .base import *  # noqa: F401, F403

DEBUG = False
EXPOSE_DEV_OTP = True
PORTAL_BASE_DOMAIN = "ucert.example.edu"
STUDENT_PORTAL_HOST = "student.ucert.example.edu"
FACULTY_PORTAL_HOST = "faculty.ucert.example.edu"
ADMIN_PORTAL_HOST = "admin.ucert.example.edu"
ALLOWED_HOSTS = [
    "localhost",
    "127.0.0.1",
    "testserver",
    STUDENT_PORTAL_HOST,
    FACULTY_PORTAL_HOST,
    ADMIN_PORTAL_HOST,
]
SECRET_KEY = base64.urlsafe_b64encode(os.urandom(48)).decode("ascii")
MASTER_KEY_ENCRYPTION_KEY_B64 = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")

_TEST_ROOT = Path(tempfile.mkdtemp(prefix="unicert_test_"))
PRIVATE_STORAGE_ROOT = _TEST_ROOT / "private_storage"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": _TEST_ROOT / "test_db.sqlite3",
    }
}

PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
]
