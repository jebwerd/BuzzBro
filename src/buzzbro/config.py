"""Load and validate config.yaml."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import yaml

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


@dataclass(frozen=True)
class Service:
    name: str
    duration: timedelta
    price: float


@dataclass(frozen=True)
class Config:
    shop_name: str
    tz: ZoneInfo
    services: dict[str, Service]
    hours: dict[int, tuple[time, time]]  # weekday number -> (open, close)
    buffer: timedelta
    min_notice: timedelta
    book_ahead: timedelta
    max_upcoming: int
    notes: str


def load_config(path: Path) -> Config:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))

    services = {}
    for name, details in raw["services"].items():
        if details["minutes"] <= 0:
            raise ValueError(f"services.{name}: minutes must be greater than zero")
        key = name.lower()
        services[key] = Service(key, timedelta(minutes=details["minutes"]), details["price"])

    hours = {}
    for day, (opens, closes) in raw["hours"].items():
        if day not in DAYS:
            raise ValueError(f"hours: unknown day {day!r}; use one of {', '.join(DAYS)}")
        start, end = time.fromisoformat(opens), time.fromisoformat(closes)
        if start >= end:
            raise ValueError(f"hours.{day}: opening time must be before closing time")
        hours[DAYS.index(day)] = (start, end)

    if not services or not hours:
        raise ValueError("list at least one service and one open day")

    return Config(
        shop_name=raw["shop_name"],
        tz=ZoneInfo(raw["timezone"]),
        services=services,
        hours=hours,
        buffer=timedelta(minutes=raw.get("buffer_minutes", 0)),
        min_notice=timedelta(minutes=raw.get("min_notice_minutes", 60)),
        book_ahead=timedelta(days=raw.get("book_ahead_days", 45)),
        max_upcoming=raw.get("max_upcoming_per_caller", 3),
        notes=raw.get("notes") or "",
    )
