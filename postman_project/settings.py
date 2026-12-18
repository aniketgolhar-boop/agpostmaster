"""
Django settings for postman_project.
"""

import os
import socket
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv(env_path):
    """Load KEY=VALUE pairs from a local .env file without overriding OS env vars."""
    if not env_path.is_file():
        return
    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key:
                os.environ.setdefault(key, val)
    except Exception:
        pass


_load_dotenv(BASE_DIR / ".env")

SECRET_KEY = os.environ.get(
    "DJANGO_SECRET_KEY",
    "django-insecure-postman-clone-dev-key-change-in-production",
)

DEBUG = os.environ.get("DJANGO_DEBUG", "True").lower() in ("1", "true", "yes")

ALLOWED_HOSTS = ["*"]


def _get_local_ipv4_addresses():
    ips = {"127.0.0.1", "localhost", "192.168.1.61"}
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if ip:
                ips.add(ip)
    except Exception:
        pass
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            ips.add(s.getsockname()[0])
    except Exception:
        pass
    return sorted(ips)


_PORT = os.environ.get("DJANGO_PORT", "8000")
CSRF_TRUSTED_ORIGINS = (
    [f"http://{host}:{_PORT}" for host in _get_local_ipv4_addresses()]
    + [f"http://{host}" for host in _get_local_ipv4_addresses()]
    + [
        "https://*.onrender.com",
        "http://*.onrender.com",
    ]
)

_render_host = os.environ.get("RENDER_EXTERNAL_HOSTNAME", "").strip()
if _render_host:
    CSRF_TRUSTED_ORIGINS.append(f"https://{_render_host}")
    CSRF_TRUSTED_ORIGINS.append(f"http://{_render_host}")

_render_url = os.environ.get("RENDER_EXTERNAL_URL", "").strip().rstrip("/")
if _render_url:
    CSRF_TRUSTED_ORIGINS.append(_render_url)

_extra_csrf = os.environ.get("DJANGO_CSRF_TRUSTED_ORIGINS", "")
for _origin in _extra_csrf.split(","):
    _origin = _origin.strip().rstrip("/")
    if _origin:
        CSRF_TRUSTED_ORIGINS.append(_origin)

CSRF_TRUSTED_ORIGINS = sorted(set(CSRF_TRUSTED_ORIGINS))

# Trust Render / reverse-proxy HTTPS headers so Origin checks match https://
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
USE_X_FORWARDED_HOST = True
# Allow Razorpay Checkout 3DS / NetBanking / UPI popups to communicate with parent window
SECURE_CROSS_ORIGIN_OPENER_POLICY = "same-origin-allow-popups"

APP_BASE_VERSION = "1.9.1"
_git_sha = os.environ.get("RENDER_GIT_COMMIT", "").strip()[:8]
APP_VERSION = os.environ.get("APP_VERSION") or (
    f"{APP_BASE_VERSION}-{_git_sha}" if _git_sha else APP_BASE_VERSION
)

# Razorpay payment gateway credentials (set in .env locally or Render Environment)
RAZORPAY_KEY_ID = os.environ.get("RAZORPAY_KEY_ID", "").strip()
RAZORPAY_KEY_SECRET = os.environ.get("RAZORPAY_KEY_SECRET", "").strip()

CSRF_COOKIE_SECURE = False
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SAMESITE = "Lax"

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "api_client",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "postman_project.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "api_client.context_processors.app_meta",
            ],
        },
    },
]

WSGI_APPLICATION = "postman_project.wsgi.application"
ASGI_APPLICATION = "postman_project.asgi.application"

_database_url = os.environ.get("DATABASE_URL", "").strip()
if _database_url:
    try:
        import dj_database_url

        DATABASES = {
            "default": dj_database_url.parse(
                _database_url,
                conn_max_age=600,
                conn_health_checks=True,
            )
        }
    except ImportError:
        from urllib.parse import urlparse

        _parsed = urlparse(_database_url)
        DATABASES = {
            "default": {
                "ENGINE": "django.db.backends.postgresql",
                "NAME": _parsed.path.lstrip("/"),
                "USER": _parsed.username or "",
                "PASSWORD": _parsed.password or "",
                "HOST": _parsed.hostname or "",
                "PORT": str(_parsed.port or "5432"),
                "CONN_MAX_AGE": 600,
            }
        }
else:
    _sqlite_path = os.environ.get("SQLITE_DB_PATH", "").strip()
    if _sqlite_path:
        _db_file = Path(_sqlite_path)
        try:
            _db_file.parent.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
    else:
        _db_file = BASE_DIR / "db.sqlite3"
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": _db_file,
        }
    }

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "home"
LOGOUT_REDIRECT_URL = "login"

