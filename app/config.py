"""Application settings loaded from environment variables and .env."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")

DEFAULT_JWT_SECRET = "dev-only-change-this-secret"


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw)
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    database_url: str
    gemini_api_key: str
    gemini_model: str
    openrouter_api_key: str
    openrouter_model: str
    jwt_secret: str
    access_token_minutes: int
    redis_url: str
    cache_ttl_seconds: int
    tutor_history_messages: int
    ui_history_messages: int

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            database_url=os.getenv("DATABASE_URL", "").strip(),
            gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
            gemini_model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash").strip()
            or "gemini-3.5-flash",
            openrouter_api_key=os.getenv("OPENROUTER_API_KEY", "").strip(),
            openrouter_model=os.getenv("OPENROUTER_MODEL", "").strip()
            or "nvidia/nemotron-3.5-decision-8b:free",
            jwt_secret=os.getenv("JWT_SECRET", DEFAULT_JWT_SECRET).strip()
            or DEFAULT_JWT_SECRET,
            access_token_minutes=max(1, _env_int("ACCESS_TOKEN_MINUTES", 1440)),
            redis_url=os.getenv("REDIS_URL", "redis://localhost:6379/0").strip(),
            cache_ttl_seconds=max(0, _env_int("CACHE_TTL_SECONDS", 3600)),
            tutor_history_messages=max(0, _env_int("TUTOR_HISTORY_MESSAGES", 12)),
            ui_history_messages=max(1, _env_int("UI_HISTORY_MESSAGES", 200)),
        )


settings = Settings.from_env()
