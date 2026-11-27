"""NirmaanNetra AI — Django settings (prototype: SQLite; pilot: PostgreSQL via DATABASE_URL-style env vars)."""
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
SECRET_KEY = os.environ.get("NN_SECRET_KEY", "dev-only-change-me-nirmaannetra")
RENDER_HOST = os.environ.get("RENDER_EXTERNAL_HOSTNAME", "")  # set automatically on Render
DEBUG = os.environ.get("NN_DEBUG", "0" if RENDER_HOST else "1") == "1"
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
ALLOWED_HOSTS = os.environ.get("NN_ALLOWED_HOSTS", "*").split(",")
CSRF_TRUSTED_ORIGINS = [o for o in os.environ.get("NN_CSRF_ORIGINS", "").split(",") if o]
if RENDER_HOST:
    extra = [h for h in os.environ.get("NN_ALLOWED_HOSTS", "").split(",") if h and h != "*"]  # e.g. a custom domain
    ALLOWED_HOSTS = [RENDER_HOST, "localhost", "127.0.0.1"] + extra
    CSRF_TRUSTED_ORIGINS += [f"https://{RENDER_HOST}"] + [f"https://{h}" for h in extra]
    SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = True

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "core",
    "verification",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",  # serves CSS/JS/icons in production
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "core.middleware.NoStoreForAuthenticated",
]

ROOT_URLCONF = "nirmaannetra.urls"
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [],
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
        "core.context.globals",
    ]},
}]
WSGI_APPLICATION = "nirmaannetra.wsgi.application"

if os.environ.get("DATABASE_URL"):
    # Hosted Postgres, e.g. Supabase (use its "Session pooler" connection string — IPv4, port 5432)
    import dj_database_url
    DATABASES = {"default": dj_database_url.config(conn_max_age=60, conn_health_checks=True,
                                                   ssl_require="sslmode=disable" not in os.environ["DATABASE_URL"])}
elif os.environ.get("NN_DB_ENGINE") == "postgres":
    DATABASES = {"default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ.get("NN_DB_NAME", "nirmaannetra"),
        "USER": os.environ.get("NN_DB_USER", "nirmaannetra"),
        "PASSWORD": os.environ.get("NN_DB_PASSWORD", ""),
        "HOST": os.environ.get("NN_DB_HOST", "localhost"),
        "PORT": os.environ.get("NN_DB_PORT", "5432"),
    }}
else:
    DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / "db.sqlite3"}}

AUTH_PASSWORD_VALIDATORS = []
LANGUAGE_CODE = "en"
TIME_ZONE = "Asia/Kolkata"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
}
if os.environ.get("NN_S3_BUCKET"):
    # Photos in an S3-compatible private bucket (Supabase Storage → Storage → S3 Configuration)
    STORAGES["default"] = {"BACKEND": "core.storage.PrivateS3Storage", "OPTIONS": {
        "bucket_name": os.environ["NN_S3_BUCKET"],
        "endpoint_url": os.environ.get("NN_S3_ENDPOINT"),        # https://<project-ref>.storage.supabase.co/storage/v1/s3
        "region_name": os.environ.get("NN_S3_REGION", "ap-south-1"),
        "access_key": os.environ.get("NN_S3_ACCESS_KEY"),
        "secret_key": os.environ.get("NN_S3_SECRET_KEY"),
        "addressing_style": "path",
        "signature_version": "s3v4",
        "default_acl": None,
        "querystring_auth": True,
        "file_overwrite": False,
    }}
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
LOGIN_URL = "/accounts/login/"
LOGIN_REDIRECT_URL = "/"
LOGOUT_REDIRECT_URL = "/accounts/login/"
DATA_UPLOAD_MAX_MEMORY_SIZE = 15 * 1024 * 1024

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.SessionAuthentication",
        "rest_framework.authentication.TokenAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
}
INSTALLED_APPS.append("rest_framework.authtoken")

# ---- Verification thresholds (agree final values with DDO Botad) ----
NN = {
    "GEOFENCE_DEFAULT_M": 100,       # photo must be within this distance of sanctioned point / work boundary
    "GPS_ACCURACY_MAX_M": 30,        # reject fixes worse than this
    "VISIT_WINDOW_HOURS": 48,        # capture -> upload allowed gap (offline sync)
    "REUSE_PHASH_WINDOW": 100,       # 256-bit pHash shortlist window; every match is confirmed by ORB/ECC alignment
    "REUSE_NCC_MIN": 0.95,           # aligned band-pass correlation needed to call it the same photo
    "BLUR_MIN": 40.0,                # variance of Laplacian at 640 px width
    "DARK_MIN": 45.0,                # mean brightness
    "SCREEN_MOIRE_MAX": 0.35,        # bezel + moire score that suggests a photo of a screen
    "SITE_MIN_P": 0.45,              # work-site relevance: below this the photo is "not a work-site photo"
    "DAYLIGHT_ONLY": True,           # flag photos taken after sunset / before sunrise (sun position from GPS + time)
    "FLAG_SCORE_BELOW": 0.60,        # confidence score below which a photo is flagged for the officer
    "YOLO_WEIGHTS": os.environ.get("NN_YOLO_WEIGHTS", str(BASE_DIR / "ml_models" / "yolov8n.pt")),
    "MODEL_DIR": BASE_DIR / "ml_models",
}
