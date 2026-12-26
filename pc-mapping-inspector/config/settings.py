"""إعدادات التطبيق. كل ما يختلف بين البيئات أو يُعد سراً يأتي من متغيرات البيئة."""

import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent


def env(name: str, default: str | None = None) -> str:
    value = os.environ.get(name, default)
    if value is None:
        raise ImproperlyConfigured(f"متغير البيئة {name} مطلوب")
    return value


def env_bool(name: str, default: bool) -> bool:
    value = env(name, str(default)).strip().lower()
    if value not in ("true", "false", "1", "0"):
        raise ImproperlyConfigured(f"قيمة {name} يجب أن تكون true أو false")
    return value in ("true", "1")


def env_list(name: str, default: str = "") -> list[str]:
    return [item.strip() for item in env(name, default).split(",") if item.strip()]


DEBUG = env_bool("DEBUG", False)
SECRET_KEY = env("SECRET_KEY")
ALLOWED_HOSTS = env_list("ALLOWED_HOSTS", "localhost,127.0.0.1")
CSRF_TRUSTED_ORIGINS = env_list("CSRF_TRUSTED_ORIGINS")

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django_q",
    "accounts",
    "projects",
    "uploads",
    "inspector",
    "rules",
    "comparisons",
    "audit",
]

MIDDLEWARE = [
    "config.middleware.ClientAddressMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "config.middleware.SecurityHeadersMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    # كل صفحة تتطلب الدخول ما لم تُستثنَ صراحةً.
    "django.contrib.auth.middleware.LoginRequiredMiddleware",
    # بعد فحص الدخول، لأنه يقرأ جسم الطلب: غير المسجل يُرد قبل استقبال ملفه.
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "accounts.context_processors.access",
            ],
        },
    },
]

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": env("POSTGRES_DB", "pcmi"),
        "USER": env("POSTGRES_USER", "pcmi"),
        "PASSWORD": env("POSTGRES_PASSWORD"),
        "HOST": env("POSTGRES_HOST", "localhost"),
        "PORT": env("POSTGRES_PORT", "5432"),
        # التغيير وسجل تدقيقه ينجحان معاً أو يفشلان معاً.
        "ATOMIC_REQUESTS": True,
    }
}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# المصادقة: لإضافة LDAP أو SSO يكفي تغيير هذه القائمة. الأدوار محفوظة في التطبيق
# ولا تعتمد على طريقة الدخول.
AUTH_USER_MODEL = "accounts.User"
AUTHENTICATION_BACKENDS = env_list(
    "AUTHENTICATION_BACKENDS", "django.contrib.auth.backends.ModelBackend"
)
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "projects:list"
LOGOUT_REDIRECT_URL = "login"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 12},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "ar"
TIME_ZONE = env("TIME_ZONE", "UTC")
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
if not DEBUG:
    # اسم كل ملف يحمل بصمته، فيُحفظ في المتصفح دائماً ويتغير مع كل إصدار.
    STORAGES = {
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.ManifestStaticFilesStorage"},
    }
STATIC_ROOT = env("STATIC_ROOT", str(BASE_DIR / "staticfiles"))

# النقل الآمن مفعّل ما لم يُعطَّل صراحةً للتطوير المحلي على HTTP.
HTTPS_ONLY = env_bool("HTTPS_ONLY", True)
SECURE_SSL_REDIRECT = HTTPS_ONLY
SESSION_COOKIE_SECURE = HTTPS_ONLY
CSRF_COOKIE_SECURE = HTTPS_ONLY
SECURE_HSTS_SECONDS = int(env("HSTS_SECONDS", "3600")) if HTTPS_ONLY else 0
BEHIND_TLS_PROXY = env_bool("BEHIND_TLS_PROXY", False)
if BEHIND_TLS_PROXY:
    # لا يُفعَّل إلا خلف وكيل يكتب هذه الترويسة وX-Real-IP بنفسه فوق نسخة العميل.
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

SESSION_COOKIE_AGE = 60 * 60 * int(env("SESSION_HOURS", "8"))
SESSION_COOKIE_HTTPONLY = True
CSRF_COOKIE_HTTPONLY = True
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"
# HSTS للنطاقات الفرعية والقائمة المسبقة قرار يخص نطاق الجهة كله، لا هذا التطبيق.
SILENCED_SYSTEM_CHECKS = ["security.W005", "security.W021"]

# الدخول: محاولات فاشلة لحساب من عنوان واحد، ثم لكل الحسابات من العنوان نفسه.
LOGIN_WINDOW_MINUTES = int(env("LOGIN_WINDOW_MINUTES", "15"))
LOGIN_LIMIT = int(env("LOGIN_LIMIT", "5"))
LOGIN_LIMIT_PER_IP = int(env("LOGIN_LIMIT_PER_IP", "50"))

# الملفات المرفوعة: خارج المجلدات المنشورة، ولا يوجد مسار يقدّمها للمتصفح.
UPLOAD_ROOT = Path(env("UPLOAD_ROOT", str(BASE_DIR / "var" / "uploads")))
UPLOAD_MAX_BYTES = int(env("UPLOAD_MAX_MB", "200")) * 1024 * 1024
UPLOAD_RETENTION_DAYS = int(env("UPLOAD_RETENTION_DAYS", "30"))
PROCESSING_TIMEOUT_MINUTES = int(env("PROCESSING_TIMEOUT_MINUTES", "60"))
FILE_UPLOAD_HANDLERS = [
    "uploads.handlers.SizeLimitHandler",
    "django.core.files.uploadhandler.TemporaryFileUploadHandler",
]

# الطابور في PostgreSQL نفسها، فيُضاف الملف ومهمته في معاملة واحدة.
Q_CLUSTER = {
    "name": "pcmi",
    "orm": "default",
    "workers": int(env("WORKERS", "2")),
    "recycle": 5,  # يعيد تشغيل العامل دورياً لتحرير ذاكرة الملفات الكبيرة
    "timeout": PROCESSING_TIMEOUT_MINUTES * 60,
    "retry": PROCESSING_TIMEOUT_MINUTES * 60 + 300,  # يجب أن يتجاوز timeout
    "max_attempts": 1,
    "ack_failures": True,
    "catch_up": False,
    "poll": 1,
    "save_limit": 100,
}

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": "INFO"},
}
