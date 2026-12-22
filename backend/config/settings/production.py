"""Production settings (PostgreSQL, strict TLS/HSTS, KMS/env key, remote S3/R2 object storage, WhiteNoise SPA)."""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from config.env_loader import load_env_files

# Load .env before .env.local so explicit server environment wins over local dev overrides
_REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent
load_env_files(_REPO_ROOT / ".env", _REPO_ROOT / ".env.local")

from .base import *  # noqa: F401, F403, E402

DEBUG = False
if not SECRET_KEY:
    raise RuntimeError("DJANGO_SECRET_KEY environment variable is required in production.")

MASTER_KEY_ENCRYPTION_KEY_B64 = os.environ.get("MASTER_KEY_ENCRYPTION_KEY_B64", "")
MASTER_KEYRING_JSON = os.environ.get("MASTER_KEYRING_JSON", "")
_raw_active_ver = os.environ.get("ACTIVE_KEY_VERSION", "").strip()
ACTIVE_KEY_VERSION = int(_raw_active_ver) if _raw_active_ver.isdigit() else None
if not MASTER_KEY_ENCRYPTION_KEY_B64 and not MASTER_KEYRING_JSON:
    raise RuntimeError("MASTER_KEY_ENCRYPTION_KEY_B64 or MASTER_KEYRING_JSON is required in production.")

PORTAL_BASE_DOMAIN = os.environ.get("PORTAL_BASE_DOMAIN", "ucert.local")
STUDENT_PORTAL_HOST = os.environ.get("STUDENT_PORTAL_HOST", f"student.{PORTAL_BASE_DOMAIN}")
FACULTY_PORTAL_HOST = os.environ.get("FACULTY_PORTAL_HOST", f"faculty.{PORTAL_BASE_DOMAIN}")
ADMIN_PORTAL_HOST = os.environ.get("ADMIN_PORTAL_HOST", f"admin.{PORTAL_BASE_DOMAIN}")

_env_hosts = [h.strip() for h in os.environ.get("DJANGO_ALLOWED_HOSTS", "").split(",") if h.strip()]
ENABLE_QUICK_TUNNEL = os.environ.get("ENABLE_QUICK_TUNNEL", "false").lower() == "true"
ENABLE_TAILSCALE = os.environ.get("ENABLE_TAILSCALE", "false").lower() == "true"
_quick_hosts = [".trycloudflare.com"] if ENABLE_QUICK_TUNNEL else []
_tailscale_hosts = [".ts.net"] if ENABLE_TAILSCALE else []
ALLOWED_HOSTS = list(
    dict.fromkeys([*_env_hosts, *_quick_hosts, *_tailscale_hosts, PORTAL_BASE_DOMAIN, STUDENT_PORTAL_HOST, FACULTY_PORTAL_HOST, ADMIN_PORTAL_HOST])
)
ADMIN_ALLOWED_CIDRS = [c.strip() for c in os.environ.get("ADMIN_ALLOWED_CIDRS", "").split(",") if c.strip()]
ALLOW_WEB_POWER_OPS = os.environ.get("ALLOW_WEB_POWER_OPS", "false").lower() == "true"

# PostgreSQL (PostgreSQL via psycopg v3, never SQLite in production) with connection health checks
_raw_db_url = os.environ.get("DATABASE_URL", "").strip()
if not _raw_db_url:
    raise RuntimeError("DATABASE_URL environment variable is required in production.")
_db_url = urlparse(_raw_db_url)
_db_name = _db_url.path.lstrip("/")
if not _db_name:
    raise RuntimeError("DATABASE_URL must specify a valid database name.")
_db_qs = parse_qs(_db_url.query)
_db_options: dict[str, str] = {
    "sslmode": (_db_qs.get("sslmode", [os.environ.get("DB_SSLMODE", "require")])[0]),
}
if "channel_binding" in _db_qs:
    _db_options["channel_binding"] = _db_qs["channel_binding"][0]
_stmt_timeout_ms = os.environ.get("DB_STATEMENT_TIMEOUT_MS", "").strip()
if _stmt_timeout_ms.isdigit():
    _db_options["options"] = f"-c statement_timeout={_stmt_timeout_ms}"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": _db_url.path.lstrip("/"),
        "USER": _db_url.username or "",
        "PASSWORD": _db_url.password or "",
        "HOST": _db_url.hostname or "127.0.0.1",
        "PORT": str(_db_url.port or 5432),
        "CONN_MAX_AGE": 60,
        "CONN_HEALTH_CHECKS": True,
        "OPTIONS": _db_options,
    }
}

# Remote Private Object Storage (Cloudflare R2 / S3 / Backblaze B2)
S3_BUCKET_NAME = os.environ.get("S3_BUCKET_NAME", "")
S3_ENDPOINT_URL = os.environ.get("S3_ENDPOINT_URL", "")
S3_REGION = os.environ.get("S3_REGION", "auto")
S3_ACCESS_KEY_ID = os.environ.get("S3_ACCESS_KEY_ID", "")
S3_SECRET_ACCESS_KEY = os.environ.get("S3_SECRET_ACCESS_KEY", "")

# Serve built React SPA from WhiteNoise (single-origin HTTPS deployment)
FRONTEND_DIST_DIR = Path(os.environ.get("FRONTEND_DIST_DIR", str(BASE_DIR.parent / "frontend" / "dist")))
if FRONTEND_DIST_DIR.exists():
    WHITENOISE_ROOT = str(FRONTEND_DIST_DIR)
    STATICFILES_DIRS = [str(FRONTEND_DIST_DIR / "assets")] if (FRONTEND_DIST_DIR / "assets").exists() else []
    TEMPLATES[0]["DIRS"] = [str(FRONTEND_DIST_DIR), *TEMPLATES[0]["DIRS"]]

SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = os.environ.get("SECURE_SSL_REDIRECT", "True").lower() == "true"
SECURE_HSTS_SECONDS = 31536000
SECURE_HSTS_INCLUDE_SUBDOMAINS = True
SECURE_HSTS_PRELOAD = True

_portal_origins = [
    f"https://{STUDENT_PORTAL_HOST}",
    f"https://{FACULTY_PORTAL_HOST}",
    f"https://{ADMIN_PORTAL_HOST}",
]
_env_cors = [o.strip() for o in os.environ.get("CORS_ALLOWED_ORIGINS", "").split(",") if o.strip()]
_env_csrf = [o.strip() for o in os.environ.get("CSRF_TRUSTED_ORIGINS", "").split(",") if o.strip()]
_quick_origins = ["https://*.trycloudflare.com"] if ENABLE_QUICK_TUNNEL else []
_tailscale_origins = ["https://*.ts.net"] if ENABLE_TAILSCALE else []
CORS_ALLOWED_ORIGINS = list(dict.fromkeys([*_env_cors, *_portal_origins]))
_cors_regexes: list[str] = []
if ENABLE_QUICK_TUNNEL:
    _cors_regexes.append(r"^https://[a-zA-Z0-9-]+\.trycloudflare\.com$")
if ENABLE_TAILSCALE:
    _cors_regexes.append(r"^https://[a-zA-Z0-9.-]+\.ts\.net$")
if _cors_regexes:
    CORS_ALLOWED_ORIGIN_REGEXES = _cors_regexes
CORS_ALLOW_CREDENTIALS = True
CSRF_TRUSTED_ORIGINS = list(dict.fromkeys([*_env_csrf, *_quick_origins, *_tailscale_origins, *_portal_origins]))
