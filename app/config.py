import os
from datetime import timedelta

from dotenv import load_dotenv

# Load a local .env file (if present) before any environment variable is read.
load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"))

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _database_url():
    url = os.environ.get("DATABASE_URL")
    if url:
        # Render/Heroku style URLs use the legacy scheme; normalise to the psycopg 3 driver.
        if url.startswith("postgres://"):
            url = "postgresql://" + url[len("postgres://"):]
        if url.startswith("postgresql://"):
            url = "postgresql+psycopg://" + url[len("postgresql://"):]
        return url
    return "sqlite:///" + os.path.join(BASE_DIR, "instance", "smartclass.db")


class Config:
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-only-change-me")
    SQLALCHEMY_DATABASE_URI = _database_url()
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    WTF_CSRF_ENABLED = True
    PERMANENT_SESSION_LIFETIME = timedelta(hours=8)
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    # Set SESSION_COOKIE_SECURE=true in production (HTTPS only).
    SESSION_COOKIE_SECURE = os.environ.get("SESSION_COOKIE_SECURE", "false").lower() in ("1", "true", "yes")
    MAX_CONTENT_LENGTH = 5 * 1024 * 1024  # 5 MB uploads
    UPLOAD_FOLDER = os.environ.get("UPLOAD_FOLDER", os.path.join(BASE_DIR, "instance", "uploads"))
    ALLOWED_PHOTO_EXTENSIONS = {"png", "jpg", "jpeg"}
    LOGIN_MAX_ATTEMPTS = 5
    LOGIN_WINDOW_SECONDS = 15 * 60
    # Attendance policy defaults (overridable from the admin settings page)
    DEFAULT_GRACE_MINUTES = 10
    DEFAULT_MIN_ATTENDANCE = 75.0
    COLLEGE_NAME = os.environ.get("COLLEGE_NAME", "Demo Institute of Technology")


class TestConfig(Config):
    TESTING = True
    WTF_CSRF_ENABLED = False
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    SECRET_KEY = "test-secret"
