import os
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlparse, unquote

BASE_DIR = Path(__file__).resolve().parent.parent
E = os.environ.get

SECRET_KEY = E("DJANGO_SECRET_KEY", "dev-insecure-key")
DEBUG = E("DJANGO_DEBUG", "0") == "1"
ALLOWED_HOSTS = [h for h in E("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1,backend,testserver").split(",") if h]

INSTALLED_APPS = [
    "django.contrib.auth", "django.contrib.contenttypes", "django.contrib.sessions",
    "django.contrib.postgres", "rest_framework", "drf_spectacular", "core",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
]
ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"
SIGNUP_ENABLED = E("SIGNUP_ENABLED", "0") == "1"  # closed unless switched on
SIGNUP_MAX_PER_HOUR = int(E("SIGNUP_MAX_PER_HOUR", "10"))  # accounts CREATED per client address per hour
SIGNUP_MAX_PER_SHARED_HOUR = int(E("SIGNUP_MAX_PER_SHARED_HOUR", "60"))  # same, for private/loopback addresses (many visitors behind one proxy)
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [],
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": []},
}]

_u = urlparse(E("DATABASE_URL", "postgres://docintel:change-me@localhost:5432/docintel"))
DATABASES = {"default": {
    "ENGINE": "django.db.backends.postgresql", "NAME": _u.path.lstrip("/"),
    "USER": unquote(_u.username or ""), "PASSWORD": unquote(_u.password or ""),
    "HOST": _u.hostname, "PORT": _u.port or 5432, "CONN_MAX_AGE": 60,
}}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
USE_TZ = True
TIME_ZONE = "UTC"

# Security
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
CSRF_TRUSTED_ORIGINS = [o for o in E("CSRF_TRUSTED_ORIGINS", "http://localhost:3000").split(",") if o]
SESSION_COOKIE_SECURE = E("COOKIE_SECURE", "0") == "1"
CSRF_COOKIE_SECURE = SESSION_COOKIE_SECURE
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "SAMEORIGIN"
DATA_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 2 * 1024 * 1024

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["rest_framework.authentication.SessionAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 25,
    "EXCEPTION_HANDLER": "core.errors.handler",
    "NUM_PROXIES": int(E("NUM_PROXIES", "") or "0"),  # 0 = ignore X-Forwarded-For (DRF trusts it fully when None)
    "DEFAULT_THROTTLE_CLASSES": ["rest_framework.throttling.UserRateThrottle", "rest_framework.throttling.AnonRateThrottle"],
    "DEFAULT_THROTTLE_RATES": {"user": E("THROTTLE_USER", "600/min"), "anon": E("THROTTLE_ANON", "300/min"), "login": E("THROTTLE_LOGIN", "30/min"), "upload": E("THROTTLE_UPLOAD", "60/min"), "signup": E("THROTTLE_SIGNUP", "60/min")},
}
SPECTACULAR_SETTINGS = {"TITLE": "Document Intelligence API", "VERSION": "1.0.0", "SERVE_INCLUDE_SCHEMA": False}

# Celery
CELERY_BROKER_URL = E("REDIS_URL", "redis://localhost:6379/0")
CELERY_RESULT_BACKEND = CELERY_BROKER_URL
CELERY_TASK_ACKS_LATE = True
CELERY_TASK_REJECT_ON_WORKER_LOST = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_TASK_DEFAULT_QUEUE = "default"
CELERY_TASK_ALWAYS_EAGER = E("CELERY_EAGER", "0") == "1"
CELERY_BROKER_TRANSPORT_OPTIONS = {"visibility_timeout": 3600 * 6}

# App config
STORAGE_ROOT = Path(E("STORAGE_ROOT", str(BASE_DIR / "storage")))
REDIS_URL = E("REDIS_URL", "redis://localhost:6379/0")
# Shared cache so throttle counters are enforced across all gunicorn workers.
CACHES = {"default": {"BACKEND": "django.core.cache.backends.redis.RedisCache", "LOCATION": REDIS_URL.rsplit("/", 1)[0] + "/1"}}
MAX_UPLOAD_BYTES = int(E("MAX_UPLOAD_MB", "200")) * 1024 * 1024
MAX_BATCH_FILES = int(E("MAX_BATCH_FILES", "50"))
MAX_PDF_PAGES = int(E("MAX_PDF_PAGES", "1500"))
MAX_IMAGE_PIXELS = int(E("MAX_IMAGE_PIXELS", "60000000"))
MAX_SHEET_ROWS = int(E("MAX_SHEET_ROWS", "200000"))
LOGIN_FAIL_WINDOW_S = int(E("LOGIN_FAIL_WINDOW_S", "900"))
LOGIN_FAILS_PER_USER_IP = int(E("LOGIN_FAILS_PER_USER_IP", "5"))
LOGIN_FAILS_PER_USER = int(E("LOGIN_FAILS_PER_USER", "50"))
LOGIN_FAILS_PER_IP = int(E("LOGIN_FAILS_PER_IP", "30"))
LOGIN_FAILS_PER_SHARED_IP = int(E("LOGIN_FAILS_PER_SHARED_IP", "300"))
LOGIN_DEVICE_MAX_AGE_S = int(E("LOGIN_DEVICE_MAX_AGE_S", str(90 * 24 * 3600)))
MAX_WORKBOOK_CELLS = int(E("MAX_WORKBOOK_CELLS", "5000000"))
MAX_WORKBOOK_CHARS = int(E("MAX_WORKBOOK_CHARS", "100000000"))
MAX_ZIP_RATIO = int(E("MAX_ZIP_RATIO", "200"))
MAX_UNCOMPRESSED_MB = int(E("MAX_UNCOMPRESSED_MB", "500"))
OCR_DPI = int(E("OCR_DPI", "200"))
OCR_TIMEOUT = int(E("OCR_TIMEOUT", "60"))
OCR_LANG = E("OCR_LANG", "eng+ben")
NATIVE_TEXT_MIN_CHARS = int(E("NATIVE_TEXT_MIN_CHARS", "40"))
SEGMENT_MAX_PAGES = int(E("SEGMENT_MAX_PAGES", "8"))
WORKER_RECOVERY_STALE_S = int(E("WORKER_RECOVERY_STALE_S", "10"))
SEGMENT_MAX_CHARS = int(E("SEGMENT_MAX_CHARS", "24000"))
AMOUNT_TOLERANCE = Decimal(E("AMOUNT_TOLERANCE", "0.01"))
TASK_MAX_RETRIES = int(E("TASK_MAX_RETRIES", "3"))

# LLM / embeddings
EXTRACTION_MODE = E("EXTRACTION_MODE", "llm")  # llm | fixture (tests only) | skip (benchmarks, explicit)
LLM_BASE_URL = E("LLM_BASE_URL", "")
LLM_API_KEY = E("LLM_API_KEY", "")
LLM_MODEL = E("LLM_MODEL", "")
LLM_TIMEOUT = float(E("LLM_TIMEOUT_SECONDS", "120"))
LLM_MAX_RPM = float(E("LLM_MAX_RPM", "5"))
PROMPT_VERSION = "extract-v1"
EMBEDDING_MODEL = E("EMBEDDING_MODEL", "BAAI/bge-small-en-v1.5")
EMBEDDING_DIM = int(E("EMBEDDING_DIM", "384"))
EMBEDDINGS_ENABLED = E("EMBEDDINGS_ENABLED", "1") == "1"

LOGGING = {"version": 1, "disable_existing_loggers": False,
           "handlers": {"c": {"class": "logging.StreamHandler"}},
           "root": {"handlers": ["c"], "level": E("LOG_LEVEL", "INFO")}}
