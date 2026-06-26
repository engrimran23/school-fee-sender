"""Configuration for the License Server.

Everything is read from environment variables so the server is HOST-PORTABLE
(Render today, your own server tomorrow — just move these env vars).
"""
import os
from pathlib import Path


def _load_dotenv():
    """Tiny zero-dependency .env loader so `python app.py` picks up local secrets
    (signing key, etc.) during testing. On Render you set real env vars instead."""
    env_path = Path(__file__).resolve().parent / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip())


_load_dotenv()


def _normalize_db_url(url: str) -> str:
    # Render hands out 'postgres://...' but SQLAlchemy 2.x needs 'postgresql://...'
    if url.startswith("postgres://"):
        url = url.replace("postgres://", "postgresql://", 1)
    return url


# Database. Defaults to a local SQLite file for easy testing on your PC.
# On the real server, set DATABASE_URL to a PERSISTENT PostgreSQL (NOT Render's
# free DB, which is deleted after 90 days).
DATABASE_URL = _normalize_db_url(
    os.getenv("DATABASE_URL", "sqlite:///license_server.db")
)

# Secret for signing login tokens + browser sessions. Set a long random value.
SECRET_KEY = os.getenv("SECRET_KEY", "dev-only-change-me-to-a-long-random-string")

# Ed25519 PRIVATE key (base64 of 32 raw bytes) used to SIGN "allowed" answers.
# Generate with generate_keys.py and set it as an env var on the server.
# It must NEVER ship inside the school app — only the matching PUBLIC key does.
SIGNING_PRIVATE_KEY_B64 = os.getenv("SIGNING_PRIVATE_KEY_B64", "")

# Free trial: number of messages a school can send before a license is required.
TRIAL_LIMIT = int(os.getenv("TRIAL_LIMIT", "3"))

# How long a login token stays valid (seconds). Default 30 days.
TOKEN_MAX_AGE = int(os.getenv("TOKEN_MAX_AGE", str(30 * 24 * 3600)))
