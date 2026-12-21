"""Django settings for Syntropy.

Every environment-specific value comes from environment variables (or a git-ignored
.env file in backend/). See .env.example for the full list.
"""

from pathlib import Path

import environ

BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env(
    DJANGO_DEBUG=(bool, False),
    DJANGO_ALLOWED_HOSTS=(list, ["localhost", "127.0.0.1"]),
    CSRF_TRUSTED_ORIGINS=(list, ["http://localhost:5173", "http://localhost:4173"]),
)
environ.Env.read_env(BASE_DIR / ".env")

DEBUG = env("DJANGO_DEBUG")
SECRET_KEY = env("DJANGO_SECRET_KEY", default="insecure-dev-key-change-me" if DEBUG else None)
ALLOWED_HOSTS = env("DJANGO_ALLOWED_HOSTS")
CSRF_TRUSTED_ORIGINS = env("CSRF_TRUSTED_ORIGINS")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "drf_spectacular",
    "django_celery_beat",
    "anymail",
    "allauth",
    "allauth.account",
    "allauth.socialaccount",
    "allauth.socialaccount.providers.google",
    "allauth.headless",
    "apps.accounts",
    "apps.core",
    "apps.tenancy",
    "apps.schema_registry",
    "apps.storage",
    "apps.sync",
    "apps.ops",
    "apps.notifications",
    "apps.ingestion",
    "apps.ai",
    "apps.query",
    "apps.reports",
    "apps.exports",
    "apps.changes",
    "apps.insights",
    "apps.ledgers",
    "apps.golden",
    "apps.audit",
]

MIDDLEWARE = [
    # First, so every log line and error report for a request carries its request ID.
    "apps.ops.middleware.RequestContextMiddleware",
    "django.middleware.security.SecurityMiddleware",
    # Serves Django's static files and the built React app (FRONTEND_DIST) in production.
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "allauth.account.middleware.AccountMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# PostgreSQL is the only supported database (ADR-03), including in tests.
DATABASES = {
    "default": env.db(
        "DATABASE_URL", default="postgres://syntropy:syntropy@localhost:5432/syntropy"
    ),
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Custom user model from day one: changing it after the first migration is painful.
AUTH_USER_MODEL = "accounts.User"

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "en-gb"
# Store and transmit UTC; the workspace timezone (default Africa/Lagos) is applied in the UI.
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

# Production serves the React app from the same origin as the API (ADR-24), so the session
# cookie and CSRF token work without CORS. FRONTEND_DIST is the folder `npm run build` makes;
# its files (index.html, sw.js, assets/) are served at the site root, and any other path that
# isn't the API gets index.html so the app's own routes work.
FRONTEND_DIST = env("FRONTEND_DIST", default="")
WHITENOISE_ROOT = FRONTEND_DIST or None
WHITENOISE_INDEX_FILE = True
WHITENOISE_MIMETYPES = {".webmanifest": "application/manifest+json"}


def _frontend_headers(headers, path, url):
    # The page and the service worker must never be cached, or a release is missed.
    if url in ("/", "/index.html", "/sw.js") or url.endswith(".webmanifest"):
        headers["Cache-Control"] = "no-cache"


WHITENOISE_ADD_HEADERS_FUNCTION = _frontend_headers


def _immutable(path, url):
    # Vite names files in assets/ by their content hash, so they can be cached for a year.
    # Django's own static files keep whitenoise's default (hashed names only).
    import re

    return url.startswith("/assets/") or bool(re.search(r"\.[0-9a-f]{12}\.\w+$", url))


WHITENOISE_IMMUTABLE_FILE_TEST = _immutable

# Behind the host's HTTPS proxy (production only).
if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = env.bool("SECURE_SSL_REDIRECT", default=True)
    SECURE_REDIRECT_EXEMPT = [r"^api/health/"]
    SECURE_HSTS_SECONDS = env.int("SECURE_HSTS_SECONDS", default=60 * 60 * 24 * 30)
    SECURE_HSTS_INCLUDE_SUBDOMAINS = False
    SECURE_CONTENT_TYPE_NOSNIFF = True
    SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"
    X_FRAME_OPTIONS = "DENY"

# Session-cookie auth with CSRF on a shared domain (ADR-24), not browser-stored JWTs.
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
CSRF_FAILURE_VIEW = "apps.core.views.csrf_failure"

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    # Money and decimals travel as strings, never floats (ADR-25).
    "COERCE_DECIMAL_TO_STRING": True,
    "DATETIME_FORMAT": "iso-8601",
    # One error shape everywhere: code, plain-language message, field details.
    "EXCEPTION_HANDLER": "apps.core.exceptions.api_exception_handler",
    # Rate limits per person (spec section 20): Ask calls the AI model; queries hit the
    # database. Views opt in with throttle_scope.
    "DEFAULT_THROTTLE_RATES": {
        "ask": env("ASK_RATE", default="60/hour"),
        "login": env("LOGIN_RATE", default="10/min"),
        "query": env("QUERY_RATE", default="600/hour"),
        "invite": env("INVITE_RATE", default="30/hour"),
    },
}

SPECTACULAR_SETTINGS = {
    "TITLE": "Syntropy API",
    "DESCRIPTION": "Syntropy backend API. The frontend generates its TypeScript types from this.",
    "VERSION": "0.1.0",
    "SERVE_INCLUDE_SCHEMA": False,
    # The schema and docs are public while developing, staff-only otherwise.
    "SERVE_PERMISSIONS": [
        "rest_framework.permissions.AllowAny" if DEBUG else "rest_framework.permissions.IsAdminUser"
    ],
    "COMPONENT_SPLIT_REQUEST": True,
    # 3.1 so the SSD models (Pydantic, JSON Schema 2020-12) can be published as-is.
    "OAS_VERSION": "3.1.0",
    "ENUM_NAME_OVERRIDES": {
        "HealthStatusEnum": [("ok", "ok"), ("degraded", "degraded")],
        "ServiceStatusEnum": [("ok", "ok"), ("unavailable", "unavailable")],
        "RoleEnum": "apps.tenancy.models.Role",
        "InviteRoleEnum": [("admin", "admin"), ("editor", "editor"), ("viewer", "viewer")],
        "PeriodEnum": "apps.reports.serializers.PERIODS",
        "ImportStatusEnum": "apps.ingestion.models.IMPORT_STATUSES",
        "ReviewItemStatusEnum": "apps.ingestion.models.REVIEW_ITEM_STATUSES",
    },
}

CELERY_BROKER_URL = env("REDIS_URL", default="redis://localhost:6379/0")
CELERY_RESULT_BACKEND = CELERY_BROKER_URL
CELERY_TASK_ALWAYS_EAGER = env.bool("CELERY_TASK_ALWAYS_EAGER", default=False)
CELERY_TASK_ACKS_LATE = True
CELERY_TIMEZONE = TIME_ZONE

# Scheduled jobs live in the database (django-celery-beat), so they can be listed, paused and
# edited in /admin without a deploy. `python manage.py setup_schedules` (run by migrate)
# creates the standard ones.
CELERY_BEAT_SCHEDULER = "django_celery_beat.schedulers:DatabaseScheduler"
CELERY_WORKER_HIJACK_ROOT_LOGGER = False
CELERY_TASK_SEND_SENT_EVENT = True

# Object storage (MinIO locally, any S3-compatible service in production) for uploads. The
# bucket is private: files are only read back by the backend, never served by URL.
S3_ENDPOINT_URL = env("S3_ENDPOINT_URL", default="http://localhost:9000")
S3_ACCESS_KEY = env("S3_ACCESS_KEY", default="")
S3_SECRET_KEY = env("S3_SECRET_KEY", default="")
S3_BUCKET = env("S3_BUCKET", default="syntropy-uploads")
# "s3" (MinIO or S3) or "local" (files under backend/uploads/, for running without Docker).
UPLOAD_STORAGE = env("UPLOAD_STORAGE", default="s3")
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": (
            "django.contrib.staticfiles.storage.StaticFilesStorage"
            if DEBUG
            else "whitenoise.storage.CompressedManifestStaticFilesStorage"
        )
    },
    "uploads": {
        "BACKEND": "storages.backends.s3.S3Storage",
        "OPTIONS": {
            "endpoint_url": S3_ENDPOINT_URL,
            "access_key": S3_ACCESS_KEY,
            "secret_key": S3_SECRET_KEY,
            "bucket_name": S3_BUCKET,
            "default_acl": "private",
            "querystring_auth": True,
            "file_overwrite": False,
            "addressing_style": "path",
            "signature_version": "s3v4",
        },
    }
    if UPLOAD_STORAGE == "s3"
    else {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
        "OPTIONS": {"location": BASE_DIR / "uploads"},
    },
}
# Database backups (apps.ops.backups): nightly pg_dump to the uploads bucket, or to its own
# bucket when BACKUP_BUCKET is set, kept for BACKUP_KEEP_DAYS days.
BACKUP_BUCKET = env("BACKUP_BUCKET", default="")
BACKUP_KEEP_DAYS = env.int("BACKUP_KEEP_DAYS", default=14)
# A deleted workspace can be restored for this many days, then the nightly clean-up purges it
# (docs/data-governance.md).
WORKSPACE_PURGE_DAYS = env.int("WORKSPACE_PURGE_DAYS", default=30)
# Folder holding pg_dump/pg_restore when the ones on PATH are a different major version from
# the server (optional; see apps/ops/backups.py).
PG_BIN_DIR = env.str("PG_BIN_DIR", default="")
UPLOAD_MAX_BYTES = env.int("UPLOAD_MAX_BYTES", default=10 * 1024 * 1024)  # 10 MB per file
UPLOAD_MAX_FILES = env.int("UPLOAD_MAX_FILES", default=10)  # per workspace, at onboarding
IMPORT_MAX_FILES = env.int("IMPORT_MAX_FILES", default=500)  # per workspace, from Imports

# AI generation (Phase 4). The provider sits behind one interface (apps.ai.providers), so
# swapping Gemini for another model is a setting. GEMINI_API_KEY lives only in backend/.env.
# Use a paid (billing-linked) Gemini key for real customer data: free-tier prompts are used
# to improve Google's products.
# Groq is for testing only (docs/ai-generation.md); Gemini is the agreed provider (ADR-11).
AI_PROVIDER = env("AI_PROVIDER", default="gemini")  # "gemini" | "groq" | "fake"
GEMINI_API_KEY = env("GEMINI_API_KEY", default="")
GROQ_API_KEY = env("GROQ_API_KEY", default="")
GROQ_REASONING_EFFORT = env("GROQ_REASONING_EFFORT", default="medium")  # gpt-oss: low|medium|high
# Default (proposal, QA) models per provider. The independent QA pass uses a different model
# by default (ADR-05). AI_PROPOSAL_MODEL and AI_QA_MODEL override them.
_DEFAULT_MODELS = {
    "gemini": ("gemini-3.5-flash", "gemini-3.1-flash-lite"),
    "groq": ("openai/gpt-oss-120b", "openai/gpt-oss-20b"),
}
_proposal_model, _qa_model = _DEFAULT_MODELS.get(AI_PROVIDER, ("fake-model", "fake-model"))
AI_PROPOSAL_MODEL = env("AI_PROPOSAL_MODEL", default=_proposal_model) or _proposal_model
AI_QA_MODEL = env("AI_QA_MODEL", default=_qa_model) or _qa_model
# Ask (questions -> query AST) and insight phrasing. Scored by the Ask evaluation set.
AI_ASK_MODEL = env("AI_ASK_MODEL", default=AI_PROPOSAL_MODEL) or AI_PROPOSAL_MODEL
AI_MAX_OUTPUT_TOKENS = env.int("AI_MAX_OUTPUT_TOKENS", default=32768)
# Total AI spend allowed per workspace, in US dollars, before generation stops.
AI_WORKSPACE_BUDGET_USD = env.float("AI_WORKSPACE_BUDGET_USD", default=2.0)
# Below this confidence (proposal or QA), the design itself becomes a "must decide" item.
# Open decision (section 23): start strict, loosen with evidence from the evaluation set.
AI_REVIEW_CONFIDENCE_THRESHOLD = env.float("AI_REVIEW_CONFIDENCE_THRESHOLD", default=0.8)
AI_RETRY_DELAY_FACTOR = env.float("AI_RETRY_DELAY_FACTOR", default=1.0)
# The longest single wait before retrying an AI call, even if the provider asks for more.
AI_MAX_RETRY_WAIT_SECONDS = env.float("AI_MAX_RETRY_WAIT_SECONDS", default=20.0)
# How long one AI call may take before it is given up and tried again. A design of a large
# workbook can take Gemini over two minutes; giving up sooner only wastes the attempt.
AI_REQUEST_TIMEOUT_SECONDS = env.float("AI_REQUEST_TIMEOUT_SECONDS", default=300.0)
# ADR-34: the design prompt gets the fact sheet (facts about every row, worked out by code).
AI_FACT_SHEET = env.bool("AI_FACT_SHEET", default=True)
# ADR-34: rounds of read-only checks the design AI may run on the file before designing (the
# QA AI gets one round of its own). 0 turns investigation off, e.g. on a free-tier key.
AI_INVESTIGATION_ROUNDS = env.int("AI_INVESTIGATION_ROUNDS", default=2)
# ADR-34 phase 6: one AI call per build explains rows an AI rule doesn't fit (only when some
# rows disagree); code keeps a corrected rule only when every row agrees.
AI_EXPLAIN_MISMATCHES = env.bool("AI_EXPLAIN_MISMATCHES", default=True)
GENERATION_JOBS_PER_DAY = env.int("GENERATION_JOBS_PER_DAY", default=10)  # per workspace
ASK_QUESTIONS_PER_DAY = env.int("ASK_QUESTIONS_PER_DAY", default=200)  # AI calls, per workspace

# Cache: Redis when available (shared by web and workers, used for job-failure counts and
# heartbeats), local memory otherwise.
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": env("REDIS_URL"),
    }
    if env("REDIS_URL", default="")
    else {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}
}

# Accounts: django-allauth in headless mode for sign-up, email verification and password
# reset (engineering conventions, section 24), on the same session cookie (ADR-24).
AUTHENTICATION_BACKENDS = [
    "django.contrib.auth.backends.ModelBackend",
    "allauth.account.auth_backends.AuthenticationBackend",
]
ACCOUNT_LOGIN_METHODS = {"email", "username"}
ACCOUNT_SIGNUP_FIELDS = ["email*", "password1*"]
ACCOUNT_USER_MODEL_USERNAME_FIELD = "username"
ACCOUNT_EMAIL_VERIFICATION = "mandatory"
ACCOUNT_UNIQUE_EMAIL = True
ACCOUNT_EMAIL_VERIFICATION_BY_CODE_ENABLED = False
ACCOUNT_LOGIN_ON_EMAIL_CONFIRMATION = True
ACCOUNT_CONFIRM_EMAIL_ON_GET = False
ACCOUNT_EMAIL_CONFIRMATION_EXPIRE_DAYS = 3
ACCOUNT_RATE_LIMITS = {"confirm_email": "1/m/key", "reset_password": "5/m/ip,3/m/key"}
ACCOUNT_ADAPTER = "apps.accounts.adapter.AccountAdapter"
ACCOUNT_SIGNUP_FORM_CLASS = "apps.accounts.forms.SignupForm"
# Don't email addresses that have no account (a password-reset request for a stranger).
ACCOUNT_EMAIL_UNKNOWN_ACCOUNTS = False
ACCOUNT_EMAIL_SUBJECT_PREFIX = ""
HEADLESS_ONLY = True
HEADLESS_CLIENTS = ("browser",)
FRONTEND_URL = env("FRONTEND_URL", default="http://localhost:5173").rstrip("/")
HEADLESS_FRONTEND_URLS = {
    "account_confirm_email": f"{FRONTEND_URL}/account/verify-email/{{key}}",
    "account_reset_password": f"{FRONTEND_URL}/account/reset-password",
    "account_reset_password_from_key": f"{FRONTEND_URL}/account/reset-password/{{key}}",
    "account_signup": f"{FRONTEND_URL}/signup",
    "socialaccount_login_error": f"{FRONTEND_URL}/account/provider/callback",
}

# Google sign-in (spec section 16). Off until GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET are set
# in .env; docs/google-sign-in.md has the setup. Google confirms the email address, so a Google
# sign-in with the email of an existing account signs in to that account.
GOOGLE_CLIENT_ID = env("GOOGLE_CLIENT_ID", default="")
GOOGLE_CLIENT_SECRET = env("GOOGLE_CLIENT_SECRET", default="")
SOCIALACCOUNT_PROVIDERS = {
    "google": {
        "APPS": (
            [{"client_id": GOOGLE_CLIENT_ID, "secret": GOOGLE_CLIENT_SECRET}]
            if GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET
            else []
        ),
        "SCOPE": ["profile", "email"],
        "AUTH_PARAMS": {"access_type": "online", "prompt": "select_account"},
        "EMAIL_AUTHENTICATION": True,
    }
}
SOCIALACCOUNT_EMAIL_AUTHENTICATION = True
SOCIALACCOUNT_EMAIL_AUTHENTICATION_AUTO_CONNECT = True
SOCIALACCOUNT_EMAIL_VERIFICATION = "none"  # Google has already confirmed the address
SOCIALACCOUNT_STORE_TOKENS = False

# Email: one sending interface (apps.notifications), Celery jobs with retries. Locally the
# SMTP backend points at Mailpit (http://localhost:8025); production uses Resend through
# django-anymail (Operations providers, section 23).
EMAIL_PROVIDER = env("EMAIL_PROVIDER", default="smtp")  # "smtp" (Mailpit) | "resend" | "console"
EMAIL_BACKEND = {
    "smtp": "django.core.mail.backends.smtp.EmailBackend",
    "resend": "anymail.backends.resend.EmailBackend",
    "console": "django.core.mail.backends.console.EmailBackend",
    "locmem": "django.core.mail.backends.locmem.EmailBackend",
}[EMAIL_PROVIDER]
EMAIL_HOST = env("EMAIL_HOST", default="localhost")
EMAIL_PORT = env.int("EMAIL_PORT", default=1025)
EMAIL_TIMEOUT = 10
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", default="Syntropy <hello@syntropy.local>")
SERVER_EMAIL = DEFAULT_FROM_EMAIL
ANYMAIL = {
    "RESEND_API_KEY": env("RESEND_API_KEY", default=""),
    # Signing secret of the Resend webhook that reports bounces and complaints.
    "RESEND_SIGNING_SECRET": env("RESEND_SIGNING_SECRET", default=""),
}
# Who hears about jobs that keep failing (comma-separated). Sentry alerts as well, when on.
OPS_ALERT_EMAILS = env.list("OPS_ALERT_EMAILS", default=[])
OPS_ALERT_FAILURES = env.int("OPS_ALERT_FAILURES", default=3)  # failures of one job...
OPS_ALERT_WINDOW_SECONDS = env.int("OPS_ALERT_WINDOW_SECONDS", default=900)  # ...within this

# Error tracking (Sentry), off unless SENTRY_DSN is set. Reports carry workspace and job IDs
# as tags and never record values: no request bodies, cookies, query strings, local
# variables or task arguments (see apps.ops.monitoring).
SENTRY_DSN = env("SENTRY_DSN", default="")
SENTRY_ENVIRONMENT = env("SENTRY_ENVIRONMENT", default="development" if DEBUG else "production")
SENTRY_TRACES_SAMPLE_RATE = env.float("SENTRY_TRACES_SAMPLE_RATE", default=1.0 if DEBUG else 0.1)

# Structured JSON logs on stdout, one object per line, with request, workspace and job IDs.
LOG_LEVEL = env("LOG_LEVEL", default="INFO")
LOG_FORMAT = env("LOG_FORMAT", default="json")  # "json" | "text" (easier to read locally)
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": {"context": {"()": "apps.ops.logging.ContextFilter"}},
    "formatters": {
        "json": {"()": "apps.ops.logging.JsonFormatter"},
        "text": {
            "format": "%(asctime)s %(levelname)s %(name)s %(message)s "
            "[request=%(request_id)s workspace=%(workspace_id)s job=%(job_id)s]"
        },
    },
    "handlers": {
        "stdout": {
            "class": "logging.StreamHandler",
            "filters": ["context"],
            "formatter": LOG_FORMAT,
        }
    },
    "root": {"handlers": ["stdout"], "level": LOG_LEVEL},
    "loggers": {
        "django.db.backends": {"level": "WARNING"},
        "celery": {"level": "INFO"},
    },
}

from apps.ops.monitoring import init_sentry  # noqa: E402

init_sentry()

# Query engine (spec section 10): every read runs read-only with a timeout, under a role
# that can only SELECT the record tables, and is refused if its estimated cost is too high.
QUERY_TIMEOUT_MS = env.int("QUERY_TIMEOUT_MS", default=5000)
QUERY_MAX_COST = env.float("QUERY_MAX_COST", default=2_000_000.0)
# The most records one CSV export may hold (apps/exports); filter the table for more.
EXPORT_MAX_ROWS = env.int("EXPORT_MAX_ROWS", default=100_000)
QUERY_DB_ROLE = env("QUERY_DB_ROLE", default="syntropy_query")
# Insight cards (spec section 10): an AI model may rephrase a card's sentence, checked to keep
# the computed numbers. Off by default: the template sentences read fine on their own.
INSIGHT_PHRASING = env.bool("INSIGHT_PHRASING", default=False)
# Unusual days: the AI judges each candidate day and says why (apps/insights/anomalies.py).
# Off: every candidate is shown with a plain sentence.
ANOMALY_AI = env.bool("ANOMALY_AI", default=True)
# The weekly digest goes out on Monday from this hour, in each workspace's time zone.
DIGEST_HOUR = env.int("DIGEST_HOUR", default=7)
# Ledger photos (apps/ledgers): the longest side kept and sent to the AI, and the upload limit.
LEDGER_IMAGE_MAX_SIDE = env.int("LEDGER_IMAGE_MAX_SIDE", default=2400)
LEDGER_UPLOAD_MAX_BYTES = env.int("LEDGER_UPLOAD_MAX_BYTES", default=15 * 1024 * 1024)
# Read every page twice, the second time with the QA model, and flag what the two disagree on.
LEDGER_SECOND_READING = env.bool("LEDGER_SECOND_READING", default=True)
# Nightly arrangement suggestions (apps/changes/arrange.py): the AI may suggest fields for
# phrases that recur in notes, at most once a week per workspace. It sees table and field
# names and the recurring phrases with their counts, never whole records.
ARRANGE_AI = env.bool("ARRANGE_AI", default=True)
