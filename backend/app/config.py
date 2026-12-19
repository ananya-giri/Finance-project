import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent.parent
DATA_DIR = BASE_DIR / "data"
UPLOAD_DIR = DATA_DIR / "uploads"
STORAGE_DIR = DATA_DIR / "storage"

# Load backend/.env (then repo-root .env) when python-dotenv is installed.
# Environment variables already set by the deployment always win.
try:
    from dotenv import load_dotenv

    load_dotenv(BASE_DIR / "backend" / ".env", override=False)
    load_dotenv(BASE_DIR / ".env", override=False)
except ImportError:
    pass

# Ensure data directories exist
DATA_DIR.mkdir(parents=True, exist_ok=True)
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
STORAGE_DIR.mkdir(parents=True, exist_ok=True)

DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{DATA_DIR / 'fintech.db'}")

# Ingestion configuration
DEFAULT_HISTORY_YEARS = 5
SEC_EDGAR_USER_AGENT = os.getenv(
    "SEC_EDGAR_USER_AGENT",
    "FinIntel/1.0 (financial intelligence research; contact@example.com)",
)

# Automated report monitoring interval (minutes)
AUTO_UPDATE_POLL_INTERVAL_MINUTES = int(os.getenv("AUTO_UPDATE_POLL_INTERVAL_MINUTES", "60"))
SCHEDULER_ENABLED = os.getenv("FININTEL_SCHEDULER_ENABLED", "true").lower() not in {"0", "false", "no"}

# Sample/seed market events are demo data. They are never seeded or used as
# live intelligence unless an operator explicitly opts in for a demo.
ALLOW_SAMPLE_EVENTS = os.getenv("FININTEL_ALLOW_SAMPLE_EVENTS", "false").lower() in {"1", "true", "yes"}

# Optional LLM narration (CrewAI / Gemini). The deterministic
# agents remain the system of record when this is not configured.
GOOGLE_API_KEY = os.getenv("GOOGLE_API_KEY") or os.getenv("GEMINI_API_KEY") or ""
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.0-flash")

# Browser origins allowed to call the API (comma-separated). Defaults to
# local development origins; wildcard "*" is stripped so it can never be
# combined with allow_credentials=True.
CORS_ORIGINS = [
    origin.strip()
    for origin in os.getenv(
        "FININTEL_CORS_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5173,http://localhost:8000,http://127.0.0.1:8000",
    ).split(",")
    if origin.strip() and origin.strip() != "*"
]

# Authentication, Session & Rate Limiting
AUTH_REQUIRED = os.getenv("FININTEL_AUTH_REQUIRED", "true").lower() not in {"0", "false", "no"}
SESSION_SECRET = os.getenv("FININTEL_SESSION_SECRET") or secrets.token_urlsafe(48)
SESSION_TTL_MINUTES = max(5, int(os.getenv("FININTEL_SESSION_TTL_MINUTES", "480")))
API_KEY = os.getenv("FININTEL_API_KEY", "")
RATE_LIMIT_PER_MIN = max(10, int(os.getenv("FININTEL_RATE_LIMIT_PER_MIN", "120")))
EXPENSIVE_RATE_LIMIT_PER_MIN = max(5, int(os.getenv("FININTEL_EXPENSIVE_RATE_LIMIT_PER_MIN", "25")))
ALLOW_EXTERNAL_MODEL_PATH = os.getenv("FININTEL_ALLOW_EXTERNAL_MODEL_PATH", "false").lower() in {"1", "true", "yes"}
