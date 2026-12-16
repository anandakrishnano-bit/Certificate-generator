"""Base Django settings for CMS (Certificate Management System) (OWASP ASVS 5.0 aligned)."""

from __future__ import annotations

import os
import re
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent.parent

SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "corsheaders",
    "apps.accounts",
    "apps.audit",
    "apps.masterdata",
    "apps.certificates",
]

MIDDLEWARE = [
    "apps.audit.observability.CorrelationAndMetricsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "apps.accounts.middleware.SecurityHeadersAndSessionMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

AUTH_USER_MODEL = "accounts.User"

# Argon2id password hashing (primary)
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
]

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 8}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "Asia/Kolkata"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

# Private storage outside any static/public web directory
PRIVATE_STORAGE_ROOT = Path(os.environ.get("PRIVATE_STORAGE_ROOT", str(BASE_DIR / "private_storage")))

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Session & Cookie Security (host-only cookies so sessions never leak across portal subdomains)
SESSION_ENGINE = "django.contrib.sessions.backends.db"
SESSION_COOKIE_DOMAIN = None
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_AGE = 1800  # 30 minutes
SESSION_SAVE_EVERY_REQUEST = True
CSRF_COOKIE_DOMAIN = None
CSRF_COOKIE_SAMESITE = "Lax"
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"

# File Upload Limits (15 MB)
DATA_UPLOAD_MAX_MEMORY_SIZE = 15 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 15 * 1024 * 1024
MAX_PDF_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_EXCEL_UPLOAD_BYTES = 15 * 1024 * 1024
MAX_ATTACHMENT_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_PDF_PAGE_COUNT = 10

# Rate Limiting, Proxy Trust & Observability
LOGIN_MAX_FAILURES = 5
LOGIN_LOCKOUT_SECONDS = 300
TRUSTED_PROXY_IPS = [
    ip.strip() for ip in os.environ.get("TRUSTED_PROXY_IPS", "127.0.0.1,::1").split(",") if ip.strip()
]
SLOW_REQUEST_MS = int(os.environ.get("SLOW_REQUEST_MS", "1000"))
SLOW_SQL_MS = int(os.environ.get("SLOW_SQL_MS", "250"))

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 25,
    "EXCEPTION_HANDLER": "config.exceptions.unicert_exception_handler",
}

# Optional free institutional SMTP configuration (empty by default -> disabled)
EMAIL_HOST = os.environ.get("EMAIL_HOST", "").strip()
EMAIL_PORT = int(os.environ.get("EMAIL_PORT", "587") or 587)
EMAIL_USE_TLS = os.environ.get("EMAIL_USE_TLS", "true").lower() == "true"
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "noreply@unicert.local")

_LOG_DIR = os.environ.get("LOG_DIR", "").strip()
_LOG_HANDLERS: dict = {
    "console": {
        "class": "logging.StreamHandler",
        "formatter": "structured",
    },
}
_ACTIVE_HANDLERS = ["console"]
if _LOG_DIR:
    Path(_LOG_DIR).mkdir(parents=True, exist_ok=True)
    _LOG_HANDLERS["file"] = {
        "class": "logging.handlers.RotatingFileHandler",
        "filename": str(Path(_LOG_DIR) / "unicert.log"),
        "maxBytes": 10 * 1024 * 1024,
        "backupCount": 5,
        "formatter": "structured",
    }
    _ACTIVE_HANDLERS.append("file")

ENVIRONMENT_LABEL = os.environ.get("ENVIRONMENT_LABEL", "PRODUCTION").strip() or "PRODUCTION"
# Optional isolated home-server laptop power telemetry ("auto", "true", "false")
ENABLE_LAPTOP_POWER_MONITOR = os.environ.get("ENABLE_LAPTOP_POWER_MONITOR", "auto").strip().lower() or "auto"
_LOG_ENV_TAG = re.sub(r"[^a-z0-9_-]+", "_", ENVIRONMENT_LABEL.lower()).strip("_") or "production"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "structured": {
            "format": f"%(asctime)s level=%(levelname)s env={_LOG_ENV_TAG} logger=%(name)s msg=%(message)s",
        },
    },
    "handlers": _LOG_HANDLERS,
    "root": {
        "handlers": _ACTIVE_HANDLERS,
        "level": os.environ.get("LOG_LEVEL", "INFO"),
    },
    "loggers": {
        "django.request": {"handlers": _ACTIVE_HANDLERS, "level": "WARNING", "propagate": False},
        "unicert": {"handlers": _ACTIVE_HANDLERS, "level": os.environ.get("LOG_LEVEL", "INFO"), "propagate": False},
    },
}
