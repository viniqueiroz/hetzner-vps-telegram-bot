from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


def _parse_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "y", "on"}


def _parse_chat_ids(value: str | None) -> frozenset[int]:
    if not value or not value.strip():
        return frozenset()
    result: set[int] = set()
    for part in value.split(","):
        cleaned = part.strip()
        if not cleaned:
            continue
        result.add(int(cleaned))
    return frozenset(result)


@dataclass(frozen=True)
class Config:
    telegram_bot_token: str
    hetzner_api_token: str
    check_interval_seconds: int = 60
    allowed_chat_ids: frozenset[int] = frozenset()
    db_path: Path = Path("data/bot.db")
    notify_on_unavailable: bool = False
    log_level: str = "INFO"
    hetzner_api_base_url: str = "https://api.hetzner.cloud/v1"

    @classmethod
    def from_env(cls, env_file: str | Path | None = None) -> Config:
        load_dotenv(dotenv_path=env_file)

        telegram_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        if not telegram_token:
            raise ValueError("TELEGRAM_BOT_TOKEN não configurado no ambiente ou .env")

        hetzner_token = os.getenv("HETZNER_API_TOKEN", "").strip()
        if not hetzner_token:
            raise ValueError("HETZNER_API_TOKEN não configurado no ambiente ou .env")

        interval = int(os.getenv("CHECK_INTERVAL_SECONDS", "60"))
        if interval < 10:
            raise ValueError("CHECK_INTERVAL_SECONDS deve ser no mínimo 10 segundos")

        db_path = Path(os.getenv("DB_PATH", "data/bot.db"))
        allowed_chat_ids = _parse_chat_ids(os.getenv("ALLOWED_CHAT_IDS"))
        notify_on_unavailable = _parse_bool(os.getenv("NOTIFY_ON_UNAVAILABLE"), False)
        log_level = os.getenv("LOG_LEVEL", "INFO").strip().upper()
        base_url = os.getenv("HETZNER_API_BASE_URL", "https://api.hetzner.cloud/v1").rstrip("/")

        return cls(
            telegram_bot_token=telegram_token,
            hetzner_api_token=hetzner_token,
            check_interval_seconds=interval,
            allowed_chat_ids=allowed_chat_ids,
            db_path=db_path,
            notify_on_unavailable=notify_on_unavailable,
            log_level=log_level,
            hetzner_api_base_url=base_url,
        )
