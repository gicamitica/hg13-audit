from __future__ import annotations

import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from .config import settings

UTC = timezone.utc
DISPLAY_TZ = ZoneInfo(settings.display_timezone)


def now_utc() -> datetime:
    return datetime.now(tz=UTC)


def now_local() -> datetime:
    return now_utc().astimezone(DISPLAY_TZ)


def to_local(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise ValueError("datetime must be timezone-aware")
    return value.astimezone(DISPLAY_TZ)


def iso_utc(value: datetime | None = None) -> str:
    value = value or now_utc()
    if value.tzinfo is None:
        raise ValueError("datetime must be timezone-aware")
    return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def iso_local(value: datetime | None = None) -> str:
    value = value or now_utc()
    return to_local(value).isoformat(timespec="milliseconds")


def monotonic_ms() -> int:
    return time.monotonic_ns() // 1_000_000
