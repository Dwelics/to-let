"""Django settings for the To-Let backend.

One settings file for every environment. Values that differ between laptops,
staging and production (secrets, hosts, service addresses) come from
environment variables; see .env.example in the repository root.
DJANGO_ENV=production (the real site) and DJANGO_ENV=demo (a public showcase server) switch on
HTTPS-only settings and refuse unsafe values (config/safety.py, ADR-0010 D-55).
"""

from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

from config.env import env_bool, env_int, env_json, env_list, env_str
from config.safety import server_problems, whatsapp_template_problems

BASE_DIR = Path(__file__).resolve().parent.parent

# --- Environment -------------------------------------------------------------
# dev = a laptop; test = CI and pytest; demo = a public showcase server; production = the pilot.
DJANGO_ENV = env_str("DJANGO_ENV", "dev")
if DJANGO_ENV not in {"dev", "test", "demo", "production"}:
    raise ImproperlyConfigured(
        f"DJANGO_ENV must be dev, test, demo or production, got {DJANGO_ENV!r}."
    )
IS_PRODUCTION = DJANGO_ENV == "production"
# A server (production or demo): HTTPS only, strong secrets, the production image (D-58).
ON_SERVER = DJANGO_ENV in {"production", "demo"}

SECRET_KEY = env_str("DJANGO_SECRET_KEY")
DEBUG = env_bool("DJANGO_DEBUG", default=False)
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", default=["localhost", "127.0.0.1"])

# --- Demo mode (ADR-0010 D-55) ----------------------------------------------------------
# Sample homes marked "demo", one-tap sign-in per person on /demo/ (no password) and the phone
# code shown on screen. Laptops turn it on in docker-compose.yml; production refuses it.
DEMO_MODE = env_bool("TOLET_DEMO", default=False)
# On a public demo server the one-tap staff sign-in also needs this key once per browser
# (/demo/?key=...). Empty = no key (a laptop).
DEMO_KEY = env_str("DEMO_KEY", "")
CSRF_TRUSTED_ORIGINS = env_list("DJANGO_CSRF_TRUSTED_ORIGINS")

# --- Applications (modular monolith, plan §13.1) -----------------------------
INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.gis",
    "django.contrib.postgres",
    "rest_framework",
    # Background jobs (P3-I08, ADR-0001 §4.5): before our apps, so its app object is ready when
    # their tasks.py modules load. The `worker` service runs the jobs (docker-compose.yml).
    "procrastinate.contrib.django",
    "apps.core",
    "apps.accounts",
    "apps.listings",
    "apps.privacy",
    "apps.media",
    "apps.geo",
    "apps.ops",
    "apps.capture",
    "apps.review",
    "apps.outbox",
    "apps.seeker",
    "apps.demo",
    "apps.inbox",
    "apps.posting",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    # Adds a Content-Security-Policy only where a view asks for one (the team app, P3-I10);
    # SECURE_CSP stays empty, so other pages are unchanged.
    "django.middleware.csp.ContentSecurityPolicyMiddleware",
    # JSON API answers are never cached by a browser or a proxy (P3-T01).
    "apps.core.middleware.ApiNoStoreMiddleware",
]

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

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
                "apps.demo.context_processors.demo",
            ],
        },
    },
]

# --- Database: PostgreSQL + PostGIS -------------------------------------------
DATABASES = {
    "default": {
        "ENGINE": "django.contrib.gis.db.backends.postgis",
        "NAME": env_str("POSTGRES_DB"),
        "USER": env_str("POSTGRES_USER"),
        "PASSWORD": env_str("POSTGRES_PASSWORD"),
        "HOST": env_str("POSTGRES_HOST", "localhost"),
        "PORT": env_int("POSTGRES_PORT", default=5432),
        "CONN_MAX_AGE": env_int("POSTGRES_CONN_MAX_AGE", default=60),
        "CONN_HEALTH_CHECKS": True,
        # pytest's temporary database. Empty = Django's "test_<name>". Two test runs at the same
        # time (a browser test and the suite, or two people) each pass their own name.
        "TEST": {"NAME": env_str("POSTGRES_TEST_DB", "") or None},
    }
}
# Primary keys: Django 6.x defaults to BigAutoField, so DEFAULT_AUTO_FIELD is not set.

# --- Users and passwords -------------------------------------------------------
# Custom user model from the first migration (ADR-0001 §4.8); fields come in P3-I02/P3-I03.
AUTH_USER_MODEL = "accounts.User"
# Staff passwords: Django's own check plus one guess limit for every staff sign-in page, the
# back office's included (apps/accounts/staff_signin.py, P3-I19). The only backend, so a page
# that checks a password can't skip the limit (tests/test_security_baseline.py).
AUTHENTICATION_BACKENDS = ["apps.accounts.staff_signin.GuardedModelBackend"]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# --- Language and time (D-21: English + Kannada) -------------------------------
LANGUAGE_CODE = "en-in"
LANGUAGES = [("en", "English"), ("kn", "Kannada")]
TIME_ZONE = "Asia/Kolkata"
USE_I18N = True
# Our own date and number formats for India (Django's "en" prints US dates; its "kn" has no
# digit grouping). Money always goes through apps/core/money.py (D-36).
FORMAT_MODULE_PATH = ["config.formats"]
USE_TZ = True

# --- Static files ---------------------------------------------------------------
STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
if ON_SERVER:
    # The production image serves /static/ itself with WhiteNoise (D-58): the files are
    # collected and gzipped when the image is built (backend/Dockerfile). Only on a server:
    # the dev image has no WhiteNoise, and runserver serves the files on a laptop.
    # No hashed file names (the manifest storage): the team app's modules import each other
    # by their plain names (the phone's offline copy must match), and the vendored Leaflet
    # files point to images and a source map we don't ship.
    MIDDLEWARE.insert(1, "whitenoise.middleware.WhiteNoiseMiddleware")
    STORAGES = {
        "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
        "staticfiles": {"BACKEND": "whitenoise.storage.CompressedStaticFilesStorage"},
    }

# --- Object storage over the S3 API (dev: RustFS; production: R2/S3 at deploy) ---
S3_ENDPOINT_URL = env_str("S3_ENDPOINT_URL", "")
S3_REGION = env_str("S3_REGION", "us-east-1")
S3_ACCESS_KEY_ID = env_str("S3_ACCESS_KEY_ID")
S3_SECRET_ACCESS_KEY = env_str("S3_SECRET_ACCESS_KEY")
S3_MEDIA_BUCKET = env_str("S3_MEDIA_BUCKET", "tolet-media")
S3_ADDRESSING_STYLE = env_str("S3_ADDRESSING_STYLE", "path")
# How phones and browsers reach the storage (upload/view links are signed for this host).
# Empty = the same as S3_ENDPOINT_URL (true for R2/S3). Dev: http://localhost:9000 (compose).
S3_PUBLIC_ENDPOINT_URL = env_str("S3_PUBLIC_ENDPOINT_URL", "") or S3_ENDPOINT_URL
# Web pages allowed to upload straight to the bucket (bucket CORS, set by `init_storage`).
S3_CORS_ALLOWED_ORIGINS = env_list("S3_CORS_ALLOWED_ORIGINS")

# --- Personal-data protection (ADR-0002) ------------------------------------------
# First key encrypts, every key decrypts (rotation). LOSING THE KEYS = LOSING THE DATA.
PII_ENCRYPTION_KEYS = env_list("PII_ENCRYPTION_KEYS")
if not PII_ENCRYPTION_KEYS:
    raise ImproperlyConfigured(
        "Set PII_ENCRYPTION_KEYS (run: python scripts/make_env.py --update; see .env.example)."
    )
PII_HASH_KEY = env_str("PII_HASH_KEY")

# --- Cache: DRF rate limits keep their counters here --------------------------------
# Dev runs one process, so local memory is fine. A server must use a cache that every
# worker shares (DatabaseCache costs ₹0; Redis later): with local memory each worker counts
# separately, and a dummy cache switches rate limits off completely (config/safety.py).
# So a server uses the database cache unless env says otherwise; its table is made at each
# start (`createcachetable`, backend/docker/start.sh).
CACHES = {
    "default": {
        "BACKEND": env_str(
            "DJANGO_CACHE_BACKEND",
            "django.core.cache.backends.db.DatabaseCache"
            if ON_SERVER
            else "django.core.cache.backends.locmem.LocMemCache",
        ),
        "LOCATION": env_str("DJANGO_CACHE_LOCATION", "tolet_cache" if ON_SERVER else "tolet-dev"),
    }
}

# --- API: Django REST Framework 3.18 (ADR-0001) + phone-OTP login (ADR-0003) ----------
REST_FRAMEWORK = {
    # App: short-lived bearer tokens. Web: the Django session cookie (CSRF-checked).
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "apps.accounts.authentication.AppTokenAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ],
    # Secure by default: an endpoint is open only if it says so (AllowAny).
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    # Per client IP (apps/accounts/throttles.py). Per-phone limits are in the OTP_* settings.
    "DEFAULT_THROTTLE_RATES": {
        # High enough that one office, college or mobile network behind one address doesn't
        # block everyone; the strict limits are per phone (OTP_*, otp_login.py).
        "otp_request": "60/hour",
        "otp_verify": "120/hour",
        "token_refresh": "60/hour",
        # Upload starts per user (apps/media/api.py). A full home is ~20-40 files [E].
        "media_upload": "300/hour",
        # Field-app changes per staff member (apps/capture/api.py); ~40 calls a board [E].
        "team_write": "1200/hour",
        # Staff sign-in tries per IP, every page together: the team app, the review screen and
        # the back office (apps/accounts/staff_signin.py; also 10 wrong passwords lock a name).
        "staff_signin": "30/hour",
    },
    # Use only the real client address. DRF's default (None) trusts any X-Forwarded-For
    # header, so a client could fake a new IP on every request and dodge the rate limits.
    # Behind a proxy set DJANGO_NUM_PROXIES to their number (the deploy kit's Caddy: 1).
    "NUM_PROXIES": env_int("DJANGO_NUM_PROXIES", default=0),
    "TEST_REQUEST_DEFAULT_FORMAT": "json",
}

# --- Messages to people (P3-I08, apps/outbox) -----------------------------------------
# Each message once (an idempotency key), never between 9 pm and 8 am in India. Dev: the
# console sender writes messages to the worker's log; production refuses it (config/safety.py).
# The real one: apps.outbox.senders.WhatsAppCloudSender with the WHATSAPP_* keys below (D-59).
OUTBOX_SENDER_BACKEND = env_str("OUTBOX_SENDER_BACKEND", "apps.outbox.senders.ConsoleSender")
# The site's address in messages' links (e.g. https://homes.example.in). Empty = from the
# trusted origins or the first allowed host (apps/outbox/messages.py site_url).
SITE_URL = env_str("SITE_URL", "")

# --- WhatsApp: Meta's Cloud API (D-59; empty until the owner has the account) -------------
# The business phone number's id and a permanent access token (a system user's) from Meta.
WHATSAPP_PHONE_NUMBER_ID = env_str("WHATSAPP_PHONE_NUMBER_ID", "")
WHATSAPP_ACCESS_TOKEN = env_str("WHATSAPP_ACCESS_TOKEN", "")
WHATSAPP_GRAPH_VERSION = env_str("WHATSAPP_GRAPH_VERSION", "v26.0")
# Our outbox template key -> the approved WhatsApp template (JSON; apps/outbox/senders.py):
# {"owner.weekly_check": {"name": "owner_weekly_check", "language": {"en": "en", "kn": "kn"}}}
WHATSAPP_TEMPLATES = env_json("WHATSAPP_TEMPLATES", default={})
if _template_problems := whatsapp_template_problems(WHATSAPP_TEMPLATES):
    raise ImproperlyConfigured("\n".join(_template_problems))
# The phone code on WhatsApp (apps.accounts.otp.WhatsAppOtpSender): an approved authentication
# template's name and its languages, e.g. "en,kn" (Meta's codes; the first is the fallback).
WHATSAPP_OTP_TEMPLATE = env_str("WHATSAPP_OTP_TEMPLATE", "")
WHATSAPP_OTP_LANGUAGES = env_list("WHATSAPP_OTP_LANGUAGES", default=["en"])
# The webhook that gets the owners' answers (apps/outbox/webhook.py, P4-I06): the app's secret
# checks Meta's signature; the verify token is typed into Meta's webhook settings. Either
# empty = the webhook's address does not exist.
WHATSAPP_APP_SECRET = env_str("WHATSAPP_APP_SECRET", "")
WHATSAPP_VERIFY_TOKEN = env_str("WHATSAPP_VERIFY_TOKEN", "")
# Our WhatsApp number as people dial it, digits with the country code (e.g. 919876543210).
# A shared home's owner says yes by writing "YES <code>" to it from their own WhatsApp: free for
# both sides, and WhatsApp itself proves the number (ADR-0011 D-62). Empty = the poster's
# message shows only the code (demo mode: the demo phone at /demo/phone/ plays the owner).
WHATSAPP_PUBLIC_NUMBER = env_str("WHATSAPP_PUBLIC_NUMBER", "")
# Premium (D-68): a home shown first, marked Featured, for PREMIUM_DAYS. The owner asks on our
# WhatsApp (or the Help number) and staff turn it on in the back office after the payment.
# PREMIUM_PRICE_RUPEES = 0: the page says "ask us the price".
PREMIUM_PRICE_RUPEES = env_int("PREMIUM_PRICE_RUPEES", default=0)
PREMIUM_DAYS = env_int("PREMIUM_DAYS", default=7)

# --- Phone-OTP login (ADR-0003) -------------------------------------------------------
# NIST SP 800-63B §3.1.3: codes of 6+ random digits, used once, valid at most 10 minutes;
# wrong tries must be limited, and a new code must not reset the wrong-try count.
# Demo mode: the code is also shown on the code page (apps/demo/otp.py), never sent.
OTP_SENDER_BACKEND = env_str(
    "OTP_SENDER_BACKEND",
    "apps.demo.otp.DemoOtpSender" if DEMO_MODE else "apps.accounts.otp.ConsoleOtpSender",
)
OTP_CODE_TTL_SECONDS = 300
OTP_MAX_ATTEMPTS_PER_CODE = 5
OTP_RESEND_COOLDOWN_SECONDS = 60
OTP_MAX_SENDS_PER_PHONE_PER_DAY = 10
OTP_MAX_FAILURES_PER_PHONE_PER_DAY = 10
# NIST SP 800-63B §3.2.2: at most 100 wrong tries in a row, across codes and days; then the
# phone's login is locked until staff unlock it (apps/accounts/login_lock.py, P3-I12) [E].
OTP_MAX_CONSECUTIVE_FAILURES = 100
# Cost cap on paid SMS (plan §13.1 rule 6): codes for all phones together, rolling 24 hours.
OTP_MAX_SENDS_PER_DAY = env_int("OTP_MAX_SENDS_PER_DAY", default=2000)
# The real SMS sender (apps.accounts.otp.Msg91OtpSender, D-59): MSG91's key and its OTP
# templates, registered with DLT (India's SMS rules). Kannada empty = the English template.
MSG91_AUTH_KEY = env_str("MSG91_AUTH_KEY", "")
MSG91_OTP_TEMPLATE_ID = env_str("MSG91_OTP_TEMPLATE_ID", "")
MSG91_OTP_TEMPLATE_ID_KN = env_str("MSG91_OTP_TEMPLATE_ID_KN", "")

# App tokens (RFC 9700 §4.14: rotate refresh tokens, expire them when unused).
APP_ACCESS_TOKEN_TTL_SECONDS = 3600
APP_REFRESH_TOKEN_IDLE_DAYS = 30
# A phone that lost our reply may retry with its old refresh token for this long.
APP_REFRESH_RETRY_GRACE_SECONDS = 60

# TEMPORARY: the placeholder until the real privacy notice is written (P2-D08). Every login
# records which notice version the person accepted. Production refuses "dev-" versions; a demo
# server may keep this one.
PRIVACY_NOTICE_VERSION = env_str("PRIVACY_NOTICE_VERSION", "dev-draft-0")

# --- Email (Django 6.1 MAILERS). Dev prints emails to the console (₹0 profile) -----
MAILERS = {
    "default": {
        "BACKEND": env_str(
            "DJANGO_MAILER_BACKEND", "django.core.mail.backends.console.EmailBackend"
        ),
    },
}
if MAILERS["default"]["BACKEND"] == "django.core.mail.backends.smtp.EmailBackend":
    # A real mail server (production): its address and login; STARTTLS on port 587.
    MAILERS["default"]["OPTIONS"] = {
        "host": env_str("DJANGO_EMAIL_HOST", "") or None,
        "port": env_int("DJANGO_EMAIL_PORT", default=587),
        "username": env_str("DJANGO_EMAIL_USER", ""),
        "password": env_str("DJANGO_EMAIL_PASSWORD", ""),
        "use_tls": env_bool("DJANGO_EMAIL_USE_TLS", default=True),
        "timeout": 10,
    }
    if MAILERS["default"]["OPTIONS"]["host"] is None:
        raise ImproperlyConfigured("The SMTP mailer needs DJANGO_EMAIL_HOST (the mail server).")
# The sender address of our emails (a real domain's, or mail servers refuse them).
DEFAULT_FROM_EMAIL = SERVER_EMAIL = env_str("DJANGO_EMAIL_FROM", "To-Let <noreply@localhost>")

# --- Admin = ops console (P3-I07) ------------------------------------------------
ADMIN_URL = env_str("DJANGO_ADMIN_URL", "admin/")

# --- The team's phone app (P3-I10) ---------------------------------------------------
# The number behind "Help" in the team app (call + WhatsApp). Empty = Help shows only our
# hours (set it before the first real try in the street).
TEAM_HELP_PHONE = env_str("TEAM_HELP_PHONE", "")
# The street map behind the pin on F1-03 (P3-I15): an https tile address with {z}/{x}/{y}.
# OpenStreetMap's own tiles are free for light use under their usage policy (ADR-0007 §5c):
# the credit on the map, a Referer, no offline caching. Empty = no street map (the area's
# outline only). A busier deployment picks another tile source here (P4-L01).
TEAM_MAP_TILES = env_str("TEAM_MAP_TILES", "https://tile.openstreetmap.org/{z}/{x}/{y}.png")

# --- The seeker website (P4, ADR-0009) ---------------------------------------------------
# A form sent from a page open too long: a friendly "Please try again" (ADR-0010).
CSRF_FAILURE_VIEW = "apps.seeker.errors.csrf_failure"
# The complaints officer (IT Rules 2021) on /grievance/ (P4-I12). Empty = "being appointed".
GRIEVANCE_OFFICER_NAME = env_str("GRIEVANCE_OFFICER_NAME", "")
GRIEVANCE_OFFICER_EMAIL = env_str("GRIEVANCE_OFFICER_EMAIL", "")
GRIEVANCE_OFFICER_PHONE = env_str("GRIEVANCE_OFFICER_PHONE", "")
# A seeker stays signed in this long after the phone code (said in the privacy notice).
SEEKER_SESSION_DAYS = env_int("SEEKER_SESSION_DAYS", default=90)
# The number behind "Help" on seekers' pages (call + WhatsApp). Empty = the team app's number;
# both empty = Help shows only our hours.
SEEKER_HELP_PHONE = env_str("SEEKER_HELP_PHONE", "") or TEAM_HELP_PHONE
# Owners' numbers one seeker may see a day, after the phone code (P4-I04, D-19) [E]: enough to
# call every fitting home in one area, too few to copy the list. The same home again is free.
SEEKER_NUMBERS_PER_DAY = env_int("SEEKER_NUMBERS_PER_DAY", default=10)


# --- Logging: plain lines to the console (Docker collects them) ------------------
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"plain": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "plain"}},
    "root": {"handlers": ["console"], "level": env_str("DJANGO_LOG_LEVEL", "INFO")},
}

# --- A server (production or demo): refuse unsafe values, then force HTTPS -------------
if ON_SERVER:
    _problems = server_problems(
        DJANGO_ENV,
        debug=DEBUG,
        secret_key=SECRET_KEY,
        allowed_hosts=ALLOWED_HOSTS,
        postgres_password=DATABASES["default"]["PASSWORD"],
        s3_endpoint_url=S3_ENDPOINT_URL,
        s3_public_endpoint_url=S3_PUBLIC_ENDPOINT_URL,
        s3_cors_allowed_origins=S3_CORS_ALLOWED_ORIGINS,
        s3_access_key_id=S3_ACCESS_KEY_ID,
        s3_secret_access_key=S3_SECRET_ACCESS_KEY,
        mailer_backends=[mailer["BACKEND"] for mailer in MAILERS.values()],
        pii_encryption_keys=PII_ENCRYPTION_KEYS,
        pii_hash_key=PII_HASH_KEY,
        otp_sender_backend=OTP_SENDER_BACKEND,
        outbox_sender_backend=OUTBOX_SENDER_BACKEND,
        sender_settings={
            "MSG91_AUTH_KEY": MSG91_AUTH_KEY,
            "MSG91_OTP_TEMPLATE_ID": MSG91_OTP_TEMPLATE_ID,
            "WHATSAPP_PHONE_NUMBER_ID": WHATSAPP_PHONE_NUMBER_ID,
            "WHATSAPP_ACCESS_TOKEN": WHATSAPP_ACCESS_TOKEN,
            "WHATSAPP_OTP_TEMPLATE": WHATSAPP_OTP_TEMPLATE,
            "WHATSAPP_TEMPLATES": WHATSAPP_TEMPLATES,
        },
        cache_backends=[cache["BACKEND"] for cache in CACHES.values()],
        privacy_notice_version=PRIVACY_NOTICE_VERSION,
        demo_mode=DEMO_MODE,
        demo_key=DEMO_KEY,
    )
    if _problems:
        raise ImproperlyConfigured(f"Unsafe {DJANGO_ENV} settings:\n- " + "\n- ".join(_problems))

    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    SECURE_SSL_REDIRECT = True
    # Container health checks call these over plain HTTP inside the host.
    SECURE_REDIRECT_EXEMPT = [r"^healthz$", r"^readyz$"]
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    # Start small; raise to one year once HTTPS is proven at deploy time (P4-L01).
    SECURE_HSTS_SECONDS = env_int("DJANGO_SECURE_HSTS_SECONDS", default=3600)
    SECURE_HSTS_INCLUDE_SUBDOMAINS = env_bool(
        "DJANGO_SECURE_HSTS_INCLUDE_SUBDOMAINS", default=False
    )
    SECURE_HSTS_PRELOAD = env_bool("DJANGO_SECURE_HSTS_PRELOAD", default=False)
