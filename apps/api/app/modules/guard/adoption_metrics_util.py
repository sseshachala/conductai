"""Small helpers shared by the raw and rollup adoption-metric paths (#2682)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import sqlalchemy as sa


def iso(value):
    return value.isoformat() if value else None


def rate(num: int, den: int):
    return round(num / den, 4) if den else None


def week_start(moment: datetime) -> datetime:
    day = moment.astimezone(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    return day - timedelta(days=day.weekday())


def utc_day(ts):
    """UTC calendar day of a timestamptz expression."""
    return sa.cast(sa.func.timezone("UTC", ts), sa.Date)


def week_of(day_or_ts):
    """UTC ISO week start (timestamp) of a date or timestamp expression."""
    return sa.func.date_trunc("week", sa.cast(day_or_ts, sa.DateTime))
