"""Environment-only configuration (no credentials live in the repository)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from zoneinfo import ZoneInfo

DEFAULT_TIMEZONE = "Asia/Shanghai"


@dataclass(frozen=True)
class Settings:
    """Runtime settings, all read from environment variables."""

    database_url: str | None
    timezone: ZoneInfo
    page_size_default: int = 20
    page_size_max: int = 100
    gateway_secret: str | None = None
    allow_unsigned_identity: bool = False
    identity_max_skew: int = 300


def load_settings() -> Settings:
    tz_name = os.environ.get("SOP_TZ", DEFAULT_TIMEZONE)
    try:
        tz = ZoneInfo(tz_name)
    except Exception as exc:  # pragma: no cover - misconfiguration path
        raise RuntimeError(f"SOP_TZ is not a known time zone: {tz_name!r}") from exc
    return Settings(
        database_url=os.environ.get("DATABASE_URL"),
        timezone=tz,
        page_size_default=int(os.environ.get("SOP_PAGE_SIZE_DEFAULT", "20")),
        page_size_max=int(os.environ.get("SOP_PAGE_SIZE_MAX", "100")),
        gateway_secret=os.environ.get("SOP_GATEWAY_SECRET") or None,
        allow_unsigned_identity=os.environ.get("SOP_ALLOW_UNSIGNED_IDENTITY", "").lower()
        in {"1", "true", "yes"},
        identity_max_skew=int(os.environ.get("SOP_IDENTITY_MAX_SKEW", "300")),
    )


def require_database_url(settings: Settings) -> str:
    if not settings.database_url:
        raise RuntimeError(
            "DATABASE_URL is not set. Example: "
            "postgresql+psycopg://user:password@127.0.0.1:5432/sop"
        )
    return settings.database_url
