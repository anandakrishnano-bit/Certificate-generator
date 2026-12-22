"""Development settings (local SQLite, dev CORS, auto-generated local KEK file outside repo)."""

from __future__ import annotations

import base64
import os

from .base import *  # noqa: F401, F403

DEBUG = True
PORTAL_BASE_DOMAIN = os.environ.get("PORTAL_BASE_DOMAIN", "localhost")
STUDENT_PORTAL_HOST = os.environ.get("STUDENT_PORTAL_HOST", f"student.{PORTAL_BASE_DOMAIN}")
FACULTY_PORTAL_HOST = os.environ.get("FACULTY_PORTAL_HOST", f"faculty.{PORTAL_BASE_DOMAIN}")
ADMIN_PORTAL_HOST = os.environ.get("ADMIN_PORTAL_HOST", f"admin.{PORTAL_BASE_DOMAIN}")

ALLOWED_HOSTS = [
    "localhost",
    "127.0.0.1",
    "testserver",
    STUDENT_PORTAL_HOST,
    FACULTY_PORTAL_HOST,
    ADMIN_PORTAL_HOST,
]

# Dev-only secret key generated ephemerally or persisted in local untracked file
_DEV_RUNTIME = BASE_DIR / ".local_runtime"
_DEV_RUNTIME.mkdir(parents=True, exist_ok=True)
_SECRET_FILE = _DEV_RUNTIME / "django_dev_secret.key"
if not SECRET_KEY:
    if _SECRET_FILE.exists():
        SECRET_KEY = _SECRET_FILE.read_text(encoding="utf-8").strip()
    else:
        SECRET_KEY = base64.urlsafe_b64encode(os.urandom(48)).decode("ascii")
        _SECRET_FILE.write_text(SECRET_KEY, encoding="utf-8")

_KEK_FILE = _DEV_RUNTIME / "master_kek.key"
if not os.environ.get("MASTER_KEY_ENCRYPTION_KEY_B64"):
    if _KEK_FILE.exists():
        MASTER_KEY_ENCRYPTION_KEY_B64 = _KEK_FILE.read_text(encoding="utf-8").strip()
    else:
        MASTER_KEY_ENCRYPTION_KEY_B64 = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")
        _KEK_FILE.write_text(MASTER_KEY_ENCRYPTION_KEY_B64, encoding="utf-8")
else:
    MASTER_KEY_ENCRYPTION_KEY_B64 = os.environ["MASTER_KEY_ENCRYPTION_KEY_B64"]

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": os.environ.get("DEV_SQLITE_PATH") or (BASE_DIR / "db.sqlite3"),
    }
}

CORS_ALLOWED_ORIGINS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    f"http://{STUDENT_PORTAL_HOST}:5173",
    f"http://{FACULTY_PORTAL_HOST}:5173",
    f"http://{ADMIN_PORTAL_HOST}:5173",
]
CORS_ALLOW_CREDENTIALS = True
CSRF_TRUSTED_ORIGINS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    f"http://{STUDENT_PORTAL_HOST}:5173",
    f"http://{FACULTY_PORTAL_HOST}:5173",
    f"http://{ADMIN_PORTAL_HOST}:5173",
]
