"""Automated testing settings (isolated temp SQLite, ephemeral keys)."""

from __future__ import annotations

import atexit
import base64
import os
import shutil
import tempfile
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .base import *  # noqa: F401, F403

DEBUG = False
ALLOW_HTTP_LOCAL_CONNECTOR = True
PORTAL_BASE_DOMAIN = "cms.example.edu"
STUDENT_PORTAL_HOST = "student.cms.example.edu"
FACULTY_PORTAL_HOST = "faculty.cms.example.edu"
ADMIN_PORTAL_HOST = "admin.cms.example.edu"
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
atexit.register(shutil.rmtree, _TEST_ROOT, ignore_errors=True)
PRIVATE_STORAGE_ROOT = _TEST_ROOT / "private_storage"
STATIC_ROOT = _TEST_ROOT / "staticfiles"
STATIC_ROOT.mkdir(parents=True, exist_ok=True)

_test_db_url = os.environ.get("TEST_DATABASE_URL", "").strip()
if _test_db_url:
    _parsed = urlparse(_test_db_url)
    _qs = parse_qs(_parsed.query)
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": _parsed.path.lstrip("/") or "unicert_pgtest",
            "USER": _parsed.username or "postgres",
            "PASSWORD": _parsed.password or "",
            "HOST": _parsed.hostname or "127.0.0.1",
            "PORT": str(_parsed.port or 5432),
            "OPTIONS": {
                "sslmode": _qs.get("sslmode", ["disable"])[0],
            },
            "TEST": {
                "NAME": os.environ.get("TEST_DB_NAME", "test_unicert_pgtest"),
            },
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": _TEST_ROOT / "test_db.sqlite3",
            "OPTIONS": {"timeout": 30},
            "TEST": {
                "NAME": _TEST_ROOT / "test_db_suite.sqlite3",
            },
        }
    }

PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
]
