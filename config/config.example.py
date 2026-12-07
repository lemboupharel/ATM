"""Example configuration for ATM (AT Monitor).

Copy this file to `config/config.py` or override settings using environment
variables prefixed with `ATM_`. Never commit real secrets to version control.
"""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


class Config:
    # Flask server settings
    HOST: str = os.environ.get("ATM_HOST", "127.0.0.1")
    PORT: int = int(os.environ.get("ATM_PORT", "5000"))
    DEBUG: bool = os.environ.get("ATM_DEBUG", "false").lower() == "true"
    SECRET_KEY: str = os.environ.get("ATM_SECRET_KEY", "change-me-in-production")

    # SQLite database path
    DATABASE_PATH: str = os.environ.get(
        "ATM_DB_PATH", str(BASE_DIR / "data" / "atm.db")
    )

    # Polling interval (seconds) for checking `atq` and `atd` status
    POLL_INTERVAL_SECONDS: float = float(os.environ.get("ATM_POLL_INTERVAL", "5"))

    # Shared token required for Mode 2 (ATM Runner/Agent) event ingestion
    AGENT_TOKEN: str = os.environ.get("ATM_AGENT_TOKEN", "change-me-agent-token")

    # Log safety limits
    MAX_LOG_LINE_BYTES: int = int(os.environ.get("ATM_MAX_LOG_LINE_BYTES", "4096"))
    MAX_LOGS_PER_TASK: int = int(os.environ.get("ATM_MAX_LOGS_PER_TASK", "2000"))

    # Optional Basic Auth for Web UI / API (enable before exposing beyond localhost)
    AUTH_ENABLED: bool = os.environ.get("ATM_AUTH_ENABLED", "false").lower() == "true"
    AUTH_USERNAME: str = os.environ.get("ATM_AUTH_USERNAME", "admin")
    AUTH_PASSWORD: str = os.environ.get("ATM_AUTH_PASSWORD", "change-me")
