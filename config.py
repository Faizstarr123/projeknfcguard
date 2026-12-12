"""config.py - Loads all settings from the .env file."""

import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")


def _require(name: str) -> str:
    """Return a required setting, or stop with a clear message."""
    value = os.getenv(name)
    if not value:
        raise RuntimeError(
            f"Missing setting '{name}'. Open your .env file and add it."
        )
    return value


# --- Database ---
DB_HOST = os.getenv("DB_HOST", "localhost")
DB_PORT = int(os.getenv("DB_PORT", "3306"))
DB_USER = _require("DB_USER")
DB_PASSWORD = _require("DB_PASSWORD")
DB_NAME = os.getenv("DB_NAME", "nfcguard_db")
DB_POOL_SIZE = int(os.getenv("DB_POOL_SIZE", "5"))
DB_TIME_ZONE = os.getenv("DB_TIME_ZONE", "+08:00")

# --- App ---
APP_NAME = "NFCGuard"
APP_TAGLINE = "Smart Attendance & Absence Management System"
APP_TIMEZONE = os.getenv("APP_TIMEZONE", "Asia/Kuala_Lumpur")

# --- Uploads ---
UPLOAD_DIR = BASE_DIR / os.getenv("UPLOAD_DIR", "uploads")
MAX_PDF_MB = int(os.getenv("MAX_PDF_MB", "5"))
UPLOAD_DIR.mkdir(exist_ok=True)

# --- Used in later stages (may be empty for now) ---
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
ESP32_API_KEY = os.getenv("ESP32_API_KEY", "")

# --- Stage 5 ---
ALLOW_OFF_SCHEDULE = os.getenv("ALLOW_OFF_SCHEDULE", "false").strip().lower() == "true"
BACKEND_HOST = os.getenv("BACKEND_HOST", "0.0.0.0")
BACKEND_PORT = int(os.getenv("BACKEND_PORT", "5000"))

# --- Stage 6: PIR + face + card ---
# How long (seconds) a PIR motion event keeps the camera awake and counts for a scan
PIR_WINDOW_SECONDS = int(os.getenv("PIR_WINDOW_SECONDS", "30"))
# How long (seconds) a recognised face stays valid for a card scan
FACE_WINDOW_SECONDS = int(os.getenv("FACE_WINDOW_SECONDS", "20"))
# Turn a check off (false) for testing without that hardware
REQUIRE_PIR = os.getenv("REQUIRE_PIR", "true").strip().lower() == "true"
REQUIRE_FACE = os.getenv("REQUIRE_FACE", "true").strip().lower() == "true"