import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env", override=False)
SECRET_KEY = os.environ.get("JOBPILOT_SECRET_KEY", "django-insecure-jobpilot-local-development")
DEBUG = True
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "[::1]"]

INSTALLED_APPS = [
    "django.contrib.admin", "django.contrib.auth", "django.contrib.contenttypes",
    "django.contrib.sessions", "django.contrib.messages", "django.contrib.staticfiles", "offers",
]
MIDDLEWARE = [
    "django.contrib.sessions.middleware.SessionMiddleware", "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.auth.middleware.LoginRequiredMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
]
ROOT_URLCONF = "jobpilot.urls"
TEMPLATES = [{"BACKEND": "django.template.backends.django.DjangoTemplates", "APP_DIRS": True,
              "OPTIONS": {"context_processors": [
                  "django.template.context_processors.request", "django.contrib.auth.context_processors.auth",
                  "django.contrib.messages.context_processors.messages",
              ]}}]
DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / "db.sqlite3"}}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
LANGUAGE_CODE = "es"
TIME_ZONE = "Europe/Madrid"
USE_TZ = True

# Initial boards imported once by the job board catalog migration.
GREENHOUSE_BOARDS = {
    "typeform": "Typeform",
    "grafanalabs": "Grafana Labs",
    "elastic": "Elastic",
}
GREENHOUSE_TIMEOUT = 5
LEVER_BOARDS = {
    "prima": ("Prima", "eu"),
    "lodgify": ("Lodgify", "global"),
}
LEVER_TIMEOUT = 5
ASHBY_TIMEOUT = 5
PORTAL_TIMEOUT = 10

OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "")
OPENAI_CV_MODEL = os.environ.get("JOBPILOT_OPENAI_MODEL", "gpt-6.1-terra")

STATIC_URL = "/static/"

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "search"
LOGOUT_REDIRECT_URL = "login"
