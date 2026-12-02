"""Configuration Django du projet DocAgent.

Toutes les valeurs sensibles (clé OpenAI, identifiants PostgreSQL, URL Redis)
sont lues depuis le fichier ``.env`` via django-environ. Les valeurs par
défaut permettent de démarrer rapidement en développement.
"""

from pathlib import Path

import environ

BASE_DIR = Path(__file__).resolve().parent.parent

# ---------------------------------------------------------------------------
# Variables d'environnement
# ---------------------------------------------------------------------------
env = environ.Env(
    DJANGO_DEBUG=(bool, True),
    DJANGO_ALLOWED_HOSTS=(list, ["localhost", "127.0.0.1"]),
    DJANGO_CSRF_TRUSTED_ORIGINS=(list, []),
    DJANGO_LOG_LEVEL=(str, "INFO"),
    CORS_ALLOW_ALL_ORIGINS=(bool, True),
    CORS_ALLOWED_ORIGINS=(list, []),
    DB_CONN_MAX_AGE=(int, 60),
    CELERY_TASK_ALWAYS_EAGER=(bool, False),
    OPENAI_TEMPERATURE=(float, 0.2),
    OPENAI_TIMEOUT=(int, 60),
    OPENAI_MAX_RETRIES=(int, 2),
    DOCAGENT_ENABLE_RAG=(bool, True),
    DOCAGENT_MAX_CHARS=(int, 50000),
    DOCAGENT_CHUNK_SIZE=(int, 1200),
    DOCAGENT_CHUNK_OVERLAP=(int, 150),
)
environ.Env.read_env(BASE_DIR / ".env")

# ---------------------------------------------------------------------------
# Sécurité
# ---------------------------------------------------------------------------
SECRET_KEY = env("DJANGO_SECRET_KEY", default="django-insecure-docagent-dev-key")
DEBUG = env("DJANGO_DEBUG")
ALLOWED_HOSTS = env("DJANGO_ALLOWED_HOSTS")
CSRF_TRUSTED_ORIGINS = env("DJANGO_CSRF_TRUSTED_ORIGINS")

# ---------------------------------------------------------------------------
# Applications
# ---------------------------------------------------------------------------
INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Requis par les index PostgreSQL (HnswIndex de pgvector).
    "django.contrib.postgres",
    # Tiers
    "rest_framework",
    "drf_spectacular",
    "corsheaders",
    # Métier
    "documents",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    # CorsMiddleware doit être placé avant CommonMiddleware.
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "agentdoc.urls"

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

WSGI_APPLICATION = "agentdoc.wsgi.application"
ASGI_APPLICATION = "agentdoc.asgi.application"

# ---------------------------------------------------------------------------
# Base de données PostgreSQL + pgvector
# ---------------------------------------------------------------------------
DATABASES = {
    "default": env.db(
        "DATABASE_URL",
        default="postgres://docagent:docagent@127.0.0.1:5433/docagent",
    )
}
DATABASES["default"]["CONN_MAX_AGE"] = env("DB_CONN_MAX_AGE")

# ---------------------------------------------------------------------------
# Authentification / internationalisation
# ---------------------------------------------------------------------------
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "fr-fr"
TIME_ZONE = "Europe/Paris"
USE_I18N = True
USE_TZ = True

# ---------------------------------------------------------------------------
# Fichiers statiques
# ---------------------------------------------------------------------------
STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

# Taille maximale d'un body JSON accepté par DRF (10 Mo par défaut).
DATA_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ---------------------------------------------------------------------------
# Django REST Framework
# ---------------------------------------------------------------------------
REST_FRAMEWORK = {
    # API ouverte pour le hackathon : à restreindre en production.
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.AllowAny"],
    "DEFAULT_RENDERER_CLASSES": [
        "rest_framework.renderers.JSONRenderer",
        *(["rest_framework.renderers.BrowsableAPIRenderer"] if DEBUG else []),
    ],
    "DEFAULT_PARSER_CLASSES": ["rest_framework.parsers.JSONParser"],
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 20,
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
}

# ---------------------------------------------------------------------------
# Documentation OpenAPI / Swagger
# ---------------------------------------------------------------------------
SPECTACULAR_SETTINGS = {
    "TITLE": "DocAgent API",
    "DESCRIPTION": (
        "API REST d'analyse documentaire asynchrone. "
        "Les documents sont soumis via `POST /api/documents/`, traités par "
        "des agents Celery, puis consultés avec `GET /api/documents/{id}/`."
    ),
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
    "ENUM_NAME_OVERRIDES": {
        "DocumentStatutEnum": "documents.models.Document.Statut",
        "HealthCheckStatutEnum": "documents.serializers.HEALTH_STATUT_CHOICES",
    },
    "TAGS": [
        {
            "name": "Documents",
            "description": "Soumission, suivi et relance des traitements de documents.",
        },
        {
            "name": "Santé",
            "description": "Sondes de disponibilité des dépendances de l'application.",
        },
    ],
    "SWAGGER_UI_SETTINGS": {
        "deepLinking": True,
        "displayOperationId": True,
        "persistAuthorization": True,
    },
}

# ---------------------------------------------------------------------------
# CORS (permet l'intégration dans n'importe quelle application web)
# ---------------------------------------------------------------------------
CORS_ALLOW_ALL_ORIGINS = env("CORS_ALLOW_ALL_ORIGINS")
CORS_ALLOWED_ORIGINS = env("CORS_ALLOWED_ORIGINS")
CORS_ALLOW_HEADERS = [
    "accept",
    "authorization",
    "content-type",
    "origin",
    "user-agent",
    "x-csrftoken",
    "x-requested-with",
]

# ---------------------------------------------------------------------------
# Celery
# ---------------------------------------------------------------------------
CELERY_BROKER_URL = env("CELERY_BROKER_URL", default="redis://127.0.0.1:6380/0")
CELERY_RESULT_BACKEND = env(
    "CELERY_RESULT_BACKEND", default="redis://127.0.0.1:6380/1"
)
CELERY_TASK_ALWAYS_EAGER = env("CELERY_TASK_ALWAYS_EAGER")
CELERY_TASK_EAGER_PROPAGATES = True

CELERY_TASK_TRACK_STARTED = True
CELERY_TASK_TIME_LIMIT = 15 * 60
CELERY_TASK_SOFT_TIME_LIMIT = 14 * 60
CELERY_TASK_ACKS_LATE = True
CELERY_RESULT_EXPIRES = 24 * 60 * 60

CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
CELERY_TIMEZONE = TIME_ZONE

# En production, ne pas bloquer l'API si le broker est indisponible :
# l'échec de publication est immédiatement remonté à la vue.
CELERY_TASK_PUBLISH_RETRY = False
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
CELERY_BROKER_TRANSPORT_OPTIONS = {
    "socket_connect_timeout": 3,
    "socket_timeout": 5,
}

# ---------------------------------------------------------------------------
# OpenAI / agents
# ---------------------------------------------------------------------------
OPENAI_API_KEY = env("OPENAI_API_KEY", default="")
# Permet d'utiliser un fournisseur compatible OpenAI (Gemini, OpenRouter,
# Groq, vLLM...) : laisser vide pour api.openai.com.
OPENAI_BASE_URL = env("OPENAI_BASE_URL", default="")
OPENAI_MODEL = env("OPENAI_MODEL", default="gpt-4o-mini")
OPENAI_TEMPERATURE = env("OPENAI_TEMPERATURE")
OPENAI_TIMEOUT = env("OPENAI_TIMEOUT")
OPENAI_MAX_RETRIES = env("OPENAI_MAX_RETRIES")

OPENAI_EMBEDDING_MODEL = env(
    "OPENAI_EMBEDDING_MODEL", default="text-embedding-3-small"
)
EMBEDDING_DIMENSION = 1536  # text-embedding-3-small

DOCAGENT_MAX_CHARS = env("DOCAGENT_MAX_CHARS")
DOCAGENT_CHUNK_SIZE = env("DOCAGENT_CHUNK_SIZE")
DOCAGENT_CHUNK_OVERLAP = env("DOCAGENT_CHUNK_OVERLAP")
DOCAGENT_ENABLE_RAG = env("DOCAGENT_ENABLE_RAG")

# ---------------------------------------------------------------------------
# Logs
# ---------------------------------------------------------------------------
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "simple": {
            "format": "[{asctime}] {levelname} {name} : {message}",
            "style": "{",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "simple",
        },
    },
    "root": {
        "handlers": ["console"],
        "level": env("DJANGO_LOG_LEVEL"),
    },
    "loggers": {
        "django": {
            "handlers": ["console"],
            "level": env("DJANGO_LOG_LEVEL"),
            "propagate": False,
        },
        "documents": {
            "handlers": ["console"],
            "level": env("DJANGO_LOG_LEVEL"),
            "propagate": False,
        },
    },
}
