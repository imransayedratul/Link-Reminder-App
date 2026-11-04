"""Runtime configuration, read from environment variables (and an optional .env file).

Secrets (SMTP password, Resend API key, APP_PASSWORD, SECRET_KEY) live only here on the
server. They are never sent to the browser.
"""
import logging
import os
import secrets
from logging.handlers import RotatingFileHandler
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
ENV_FILE = Path(os.environ.get("ENV_FILE") or BASE_DIR / ".env")
load_dotenv(ENV_FILE)


def _int(name, default):
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


DATA_DIR = Path(os.environ.get("DATA_DIR") or BASE_DIR / "data")
DATA_DIR.mkdir(parents=True, exist_ok=True)
DATABASE_PATH = Path(os.environ.get("DATABASE_PATH") or DATA_DIR / "link_reminder.db")

HOST = os.environ.get("HOST", "localhost")
PORT = _int("PORT", 8080)
# RENDER_EXTERNAL_URL is set automatically on Render (https://<service>.onrender.com).
APP_BASE_URL = (os.environ.get("APP_BASE_URL") or os.environ.get("RENDER_EXTERNAL_URL")
                or f"http://localhost:{PORT}").rstrip("/")
DEFAULT_TIMEZONE = os.environ.get("DEFAULT_TIMEZONE", "Asia/Dhaka")

# Optional single-user password. When empty, the app is open to anyone who can reach it,
# so only leave it empty when the app is bound to localhost.
APP_PASSWORD = os.environ.get("APP_PASSWORD", "")


def _secret_key():
    key = os.environ.get("SECRET_KEY")
    if key:
        return key
    path = DATA_DIR / "secret_key"
    if path.exists():
        return path.read_text().strip()
    key = secrets.token_hex(32)
    path.write_text(key)
    return key


SECRET_KEY = _secret_key()

# Scheduler
RUN_SCHEDULER = os.environ.get("RUN_SCHEDULER", "1") != "0"
SCHEDULER_INTERVAL_SECONDS = max(5, _int("SCHEDULER_INTERVAL_SECONDS", 20))

# Email. These are re-read from .env by reload_email_settings(), so editing .env takes effect
# without restarting the server.
EMAIL_PROVIDER = EMAIL_FROM = SMTP_HOST = SMTP_USERNAME = SMTP_PASSWORD = SMTP_SECURITY = ""
SMTP_PORT = 587
SMTP_PORT_RAW = ""
RESEND_API_KEY = RESEND_WEBHOOK_SECRET = ""


def _env(*names, default=""):
    """First non-empty value among several variable names (e.g. SMTP_USER or SMTP_USERNAME)."""
    for name in names:
        value = os.environ.get(name)
        if value is not None and value.strip():
            return value.strip()
    return default


def reload_email_settings():
    global EMAIL_PROVIDER, EMAIL_FROM, SMTP_HOST, SMTP_PORT, SMTP_PORT_RAW, SMTP_USERNAME, SMTP_PASSWORD
    global SMTP_SECURITY, RESEND_API_KEY, RESEND_WEBHOOK_SECRET
    if ENV_FILE.exists():
        load_dotenv(ENV_FILE, override=True)
    EMAIL_PROVIDER = _env("EMAIL_PROVIDER").lower()  # "smtp" | "resend"
    EMAIL_FROM = _env("EMAIL_FROM")
    SMTP_HOST = _env("SMTP_HOST")
    SMTP_PORT_RAW = _env("SMTP_PORT", default="587")
    SMTP_PORT = int(SMTP_PORT_RAW) if SMTP_PORT_RAW.isdigit() else 0
    SMTP_USERNAME = _env("SMTP_USER", "SMTP_USERNAME")
    SMTP_PASSWORD = _env("SMTP_PASS", "SMTP_PASSWORD")
    if SMTP_HOST.lower() == "smtp.gmail.com":
        SMTP_PASSWORD = SMTP_PASSWORD.replace(" ", "")  # Google shows app passwords in groups of four
    SMTP_SECURITY = _env("SMTP_SECURITY", default="ssl" if SMTP_PORT == 465 else "starttls").lower()
    RESEND_API_KEY = _env("RESEND_API_KEY")
    RESEND_WEBHOOK_SECRET = _env("RESEND_WEBHOOK_SECRET")


reload_email_settings()


def env(name, default=""):
    """Read a setting from .env / the environment at call time (social API credentials use this)."""
    if ENV_FILE.exists():
        load_dotenv(ENV_FILE, override=True)
    return _env(name, default=default)


def setup_logging():
    fmt = logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s")
    root = logging.getLogger()
    if any(getattr(h, "_link_reminder", False) for h in root.handlers):
        return
    root.setLevel(logging.INFO)
    console = logging.StreamHandler()
    console.setFormatter(fmt)
    console._link_reminder = True
    file_handler = RotatingFileHandler(DATA_DIR / "app.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    file_handler.setFormatter(fmt)
    file_handler._link_reminder = True
    root.addHandler(console)
    root.addHandler(file_handler)
