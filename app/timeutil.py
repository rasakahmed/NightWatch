"""Strict timestamp/date parsing and Dhaka-clock helpers. Never uses the server's local zone."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

DHAKA = timezone(timedelta(hours=6))

_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+06:00$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ONE_MINUTE = timedelta(minutes=1)


def parse_ts(value: object) -> datetime | None:
    """Return an aware datetime for a valid `YYYY-MM-DDTHH:MM:SS+06:00` string, else None."""
    if not isinstance(value, str) or not _TS_RE.match(value):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def parse_date(value: object) -> date | None:
    if not isinstance(value, str) or not _DATE_RE.match(value):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def dhaka(dt: datetime) -> datetime:
    return dt.astimezone(DHAKA)


def dhaka_hour(dt: datetime) -> int:
    return dhaka(dt).hour


def dhaka_bucket(dt: datetime) -> tuple[date, int]:
    d = dhaka(dt)
    return (d.date(), d.hour)


def whole_minutes(later: datetime, earlier: datetime) -> int:
    """Whole minutes from `earlier` to `later`, rounded down."""
    return (later - earlier) // ONE_MINUTE
