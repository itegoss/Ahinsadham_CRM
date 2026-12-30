import sys
from pathlib import Path
import environ
import os
BASE_DIR = Path(__file__).resolve().parent.parent
env = environ.Env()
environ.Env.read_env(os.path.join(BASE_DIR, '.env'))

SECRET_KEY = os.environ.get('SECRET_KEY','django-insecure-87jejs-3pq9phwv^0u4p!_-3tx_xw&7fsd!l3!wqo6l4f5ct2o')
DEBUG = True
ALLOWED_HOSTS = [
    '127.0.0.1',
    'localhost',
    "admin.ahinsadham.org",
    "ahinsadham.org",
    'ahinsadham-crm-test-228092240890.us-central1.run.app',
    'ahinsadham-crm-228092240890.us-central1.run.app',
    '.run.app',
    'testserver',
]
SOCIAL_AUTH_ASSOCIATE_BY_EMAIL = True
SOCIAL_AUTH_REDIRECT_IS_HTTPS = os.getenv("ENV", "DEV") != 'DEV'
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
SOCIAL_AUTH_RAISE_EXCEPTIONS = False

# Base domain for public URLs and QR codes (can be configured via environment variable)
SITE_URL = os.environ.get('SITE_URL', 'https://admin.ahinsadham.org')

# SECURE_SSL_REDIRECT = True

CSRF_TRUSTED_ORIGINS = [
    'https://admin.ahinsadham.org',
    'https://ahinsadham.org',
    'http://localhost:8000',
    'http://127.0.0.1:8000',
    'https://ahinsadham-crm-228092240890.us-central1.run.app',
    'https://ahinsadham-crm-test-228092240890.us-central1.run.app',
]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.sitemaps",
    "social_django",  
    'heart_charity.apps.HeartCharityConfig',
    "whitenoise.runserver_nostatic",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "heart_charity.middleware.SimpleErrorPageMiddleware",
    "heart_charity.middleware.CustomSocialAuthExceptionMiddleware",
    "heart_charity.middleware.UTMAttributionMiddleware",
]

ROOT_URLCONF = "ngo.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / 'templates'], 
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "social_django.context_processors.login_redirect",
                "social_django.context_processors.backends",
            ],
        },
    },
]

WSGI_APPLICATION = "ngo.wsgi.application"
import os
ENV = os.getenv("ENV", "DEV")
if 'test' in sys.argv or os.environ.get('DATABASE_ENGINE') == 'sqlite3':
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': BASE_DIR / 'db.sqlite3',
        }
    }
else:
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.postgresql',
            'NAME': (os.environ.get('DATABASE_NAME') or '').strip(),
            'USER': (os.environ.get('DATABASE_USER') or '').strip(),
            'PASSWORD': os.environ.get('DATABASE_PASSWORD') or '',
            'HOST': (os.environ.get('DATABASE_HOST') or '').strip(),
            'PORT': (os.environ.get('DATABASE_PORT') or '5432').strip(),
            'OPTIONS': {
                'connect_timeout': 15,
            },
        }
    }

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# Internationalization
LANGUAGE_CODE = "en-us"
TIME_ZONE = "Asia/Kolkata"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
STATICFILES_STORAGE = "whitenoise.storage.CompressedManifestStaticFilesStorage"

# Authentication
AUTHENTICATION_BACKENDS = (
    'social_core.backends.google.GoogleOAuth2',
    'django.contrib.auth.backends.ModelBackend',
)

# Social auth keys
SOCIAL_AUTH_GOOGLE_OAUTH2_KEY = os.environ.get('GOOGLE_CLIENT_ID')
SOCIAL_AUTH_GOOGLE_OAUTH2_SECRET = os.environ.get('GOOGLE_CLIENT_SECRET')
SOCIAL_AUTH_GOOGLE_OAUTH2_WHITELISTED_DOMAINS = ['ahinsadham.org','itegoss.in']
SOCIAL_AUTH_GOOGLE_OAUTH2_WHITELISTED_EMAILS = ['sangalevarsha04@gmail.com']

# URLs
LOGIN_URL = 'login'
LOGOUT_URL = 'logout'
LOGIN_REDIRECT_URL = '/welcome/'
LOGOUT_REDIRECT_URL = '/'

# Session Management (Auto-logout on browser close)
SESSION_EXPIRE_AT_BROWSER_CLOSE = True
SESSION_COOKIE_AGE = 7200
SESSION_SAVE_EVERY_REQUEST = True
SESSION_COOKIE_HTTPONLY = True

# Optional: pipeline customization
SOCIAL_AUTH_PIPELINE = (
    'social_core.pipeline.social_auth.social_details',
    'social_core.pipeline.social_auth.social_uid',
    'social_core.pipeline.social_auth.auth_allowed',
    'social_core.pipeline.social_auth.social_user',
    'social_core.pipeline.social_auth.associate_by_email',
    'social_core.pipeline.user.get_username',
    'social_core.pipeline.user.create_user',
    'social_core.pipeline.social_auth.associate_user',
    'social_core.pipeline.social_auth.load_extra_data',
    'social_core.pipeline.user.user_details',
)
SOCIAL_AUTH_LOGGER = True

# Email Configuration
EMAIL_BACKEND = 'django.core.mail.backends.smtp.EmailBackend'
EMAIL_HOST = os.environ.get("EMAIL_HOST")
EMAIL_PORT = int(os.environ.get("EMAIL_PORT", 587))
EMAIL_USE_TLS = os.environ.get("EMAIL_USE_TLS", "True") == 'True'
EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "").strip()
EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "").strip()

# AWS S3 Configuration
AWS_ACCESS_KEY_ID = os.environ.get("AWS_ACCESS_KEY_ID")
AWS_SECRET_ACCESS_KEY = os.environ.get("AWS_SECRET_ACCESS_KEY")
AWS_STORAGE_BUCKET_NAME = os.environ.get("AWS_STORAGE_BUCKET_NAME")
AWS_S3_SIGNATURE_NAME = os.environ.get("AWS_S3_SIGNATURE_NAME")
AWS_S3_REGION_NAME = os.environ.get("AWS_S3_REGION_NAME")
AWS_S3_FILE_OVERWRITE = os.environ.get("AWS_S3_FILE_OVERWRITE", "False") == 'True'
AWS_DEFAULT_ACL = os.environ.get("AWS_DEFAULT_ACL")
AWS_S3_VERITY = os.environ.get("AWS_S3_VERITY", "True") == 'True'
DEFAULT_FILE_STORAGE = os.environ.get("DEFAULT_FILE_STORAGE")

# Razorpay Credentials (loaded strictly from environment; never hardcoded)
RAZORPAY_KEY_ID = os.environ.get("RAZORPAY_KEY_ID", "").strip()
RAZORPAY_KEY_SECRET = os.environ.get("RAZORPAY_KEY_SECRET", "").strip()

STORAGES = {
    "default": {
        "BACKEND": "storages.backends.gcloud.GoogleCloudStorage",
        "OPTIONS": {
            "bucket_name": os.environ.get("GS_BUCKET_NAME", "ahinsadhamm-bucket"),
            "project_id": os.environ.get("GS_PROJECT_ID", "admin-portal-516609"),
            "querystring_auth": os.environ.get("GS_QUERYSTRING_AUTH", "False") == 'True',
            "file_overwrite": os.environ.get("GS_FILE_OVERWRITE", "False") == 'True',
        },
    },
    "staticfiles": {
        "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage",
    },
}

GS_BUCKET_NAME = os.environ.get("GS_BUCKET_NAME", "ahinsadham-media")
GS_PROJECT_ID = os.environ.get("GS_PROJECT_ID", "sickbed-505105")
GS_QUERYSTRING_AUTH = os.environ.get("GS_QUERYSTRING_AUTH", "False") == 'True'
GS_DEFAULT_ACL = os.environ.get("GS_DEFAULT_ACL", None)
GS_FILE_OVERWRITE = os.environ.get("GS_FILE_OVERWRITE", "False") == 'True'
GS_IAM_SIGN_BLOB = os.environ.get("GS_IAM_SIGN_BLOB", "False") == 'True'
GS_SA_EMAIL = os.environ.get("GS_SA_EMAIL", "319338334172-compute@developer.gserviceaccount.com")

# ==============================================================================
# WhatsApp Business Cloud API Configuration (11za)
# ==============================================================================
WHATSAPP_API = os.environ.get("WHATSAPP_API", "https://api.11za.in/apis/template/sendTemplate")
WHATSAPP_ACCESS_TOKEN = os.environ.get("WHATSAPP_ACCESS_TOKEN", "")
WHATSAPP_ORIGIN_WEBSITE = os.environ.get("WHATSAPP_ORIGIN_WEBSITE", "https://www.itegoss.in/")
WHATSAPP_BUTTON_VALUE = os.environ.get("WHATSAPP_BUTTON_VALUE", "https://www.itegoss.in/")
WHATSAPP_TEMPLATE_NAME = os.environ.get("WHATSAPP_TEMPLATE_NAME", "otp")
WHATSAPP_RECEIPT_TEMPLATE_NAME = os.environ.get("WHATSAPP_RECEIPT_TEMPLATE_NAME", "utility_5671")
WHATSAPP_TEMPLATE_LANGUAGE = os.environ.get("WHATSAPP_TEMPLATE_LANGUAGE", "en")

# Razorpay Webhook Secret (loaded strictly from environment; never hardcoded)
RAZORPAY_WEBHOOK_SECRET = os.environ.get("RAZORPAY_WEBHOOK_SECRET", "").strip()

# Configurable ACH Monthly Donation Validation (testing defaults: min=1, step=1; production e.g. 500/500)
try:
    ACH_MIN_AMOUNT = max(1, int(os.environ.get("ACH_MIN_AMOUNT", "1").strip() or "1"))
except (TypeError, ValueError):
    ACH_MIN_AMOUNT = 1
try:
    ACH_AMOUNT_STEP = max(1, int(os.environ.get("ACH_AMOUNT_STEP", "1").strip() or "1"))
except (TypeError, ValueError):
    ACH_AMOUNT_STEP = 1

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {
            "format": "[{asctime}] {levelname} {name}: {message}",
            "style": "{",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "verbose",
        },
    },
    "loggers": {
        "heart_charity": {
            "handlers": ["console"],
            "level": "INFO",
            "propagate": False,
        },
    },
}

