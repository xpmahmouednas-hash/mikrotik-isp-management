"""Application configuration.

Secrets (SECRET_KEY, FERNET_KEY) are generated on first run and appended to
the local .env file. Keep a backup of .env: without FERNET_KEY the stored
router password cannot be decrypted.
"""
import os
import secrets
from pathlib import Path

from cryptography.fernet import Fernet
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
ENV_PATH = BASE_DIR / ".env"


def _bootstrap_env():
    """Load .env and generate any missing secret keys."""
    had_content = ENV_PATH.exists() and ENV_PATH.stat().st_size > 0
    if ENV_PATH.exists():
        load_dotenv(ENV_PATH)
    lines = []
    if not os.environ.get("SECRET_KEY"):
        value = secrets.token_hex(32)
        os.environ["SECRET_KEY"] = value
        lines.append(f"SECRET_KEY={value}")
    if not os.environ.get("FERNET_KEY"):
        value = Fernet.generate_key().decode()
        os.environ["FERNET_KEY"] = value
        lines.append(f"FERNET_KEY={value}")
    if lines:
        with open(ENV_PATH, "a", encoding="utf-8") as fh:
            fh.write(("\n" if had_content else "") + "\n".join(lines) + "\n")


_bootstrap_env()


def _bool(name, default=False):
    return os.environ.get(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


class Config:
    SECRET_KEY = os.environ["SECRET_KEY"]
    FERNET_KEY = os.environ["FERNET_KEY"]
    DB_PATH = os.environ.get("HOTSPOT_DB_PATH", str(BASE_DIR / "hotspot.db"))
    DATABASE_URL = os.environ.get("DATABASE_URL", "").strip()
    DATABASE_SSLMODE = os.environ.get("DATABASE_SSLMODE", "require")
    BACKUP_DIR = os.environ.get("HOTSPOT_BACKUP_DIR", str(BASE_DIR / "backups"))
    HOST = os.environ.get("HOST", "127.0.0.1")
    PORT = int(os.environ.get("PORT", "5000"))
    SESSION_COOKIE_SECURE = _bool("SESSION_COOKIE_SECURE", False)
    OPENAI_API_KEY = os.environ.get("OPENAI_API_KEY", "")
    OPENAI_MODEL = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
    OPENAI_BASE_URL = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1")
    DISABLE_BACKGROUND = _bool("DISABLE_BACKGROUND", False)
    MONITOR_INTERVAL = int(os.environ.get("MONITOR_INTERVAL", "60"))
