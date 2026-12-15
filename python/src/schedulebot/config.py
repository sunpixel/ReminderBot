"""Settings loading from environment / .env."""

import os
from dataclasses import dataclass

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    bot_token: str
    db_path: str = "schedule.sqlite3"
    poll_interval_seconds: int = 30
    wizard_timeout_seconds: int = 600


def load_settings() -> Settings:
    """Read settings from the environment (.env loaded if present).

    Raises RuntimeError when BOT_TOKEN is missing or empty.
    """
    load_dotenv(encoding="utf-8-sig")
    token = os.environ.get("BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError(
            "BOT_TOKEN is not set. Copy .env.example to .env and fill it in."
        )
    return Settings(
        bot_token=token,
        db_path=os.environ.get("DB_PATH", "schedule.sqlite3"),
        poll_interval_seconds=int(os.environ.get("POLL_INTERVAL_SECONDS", "30")),
        wizard_timeout_seconds=int(os.environ.get("WIZARD_TIMEOUT_SECONDS", "600")),
    )