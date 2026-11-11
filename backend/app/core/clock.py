"""Time helpers: every "now" and "today" in the app goes through here.

Instants are timezone-aware UTC. Calendar dates are computed in a timezone
(the user's, or the app default from `APP_TIMEZONE`), never from the server's
local clock or from UTC.
"""

from __future__ import annotations

import datetime as dt
from functools import lru_cache
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.core.config import settings

if TYPE_CHECKING:
    from app.models.user import User


def utcnow() -> dt.datetime:
    """Current instant as an aware UTC datetime."""
    return dt.datetime.now(dt.UTC)


@lru_cache(maxsize=64)
def _zone(name: str) -> ZoneInfo:
    return ZoneInfo(name)


def app_tz() -> ZoneInfo:
    """The application default timezone (`APP_TIMEZONE`)."""
    return _zone(settings.APP_TIMEZONE)


def tz_from_name(name: str | None) -> ZoneInfo:
    """Zone for an IANA name; the app default when empty or unknown."""
    if not name:
        return app_tz()
    try:
        return _zone(name)
    except (ZoneInfoNotFoundError, ValueError):
        return app_tz()


def user_tz(user: User) -> ZoneInfo:
    return tz_from_name(getattr(user, "timezone", None))


def today(tz: ZoneInfo | None = None) -> dt.date:
    """Today's calendar date in `tz` (default: the app timezone)."""
    return utcnow().astimezone(tz or app_tz()).date()


def local_date(moment: dt.datetime, tz: ZoneInfo | None = None) -> dt.date:
    """Calendar date of `moment` in `tz`. A naive `moment` is read as UTC."""
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=dt.UTC)
    return moment.astimezone(tz or app_tz()).date()


def month_bounds(year: int, month: int) -> tuple[dt.date, dt.date]:
    """First and last day of a month."""
    first = dt.date(year, month, 1)
    nxt = dt.date(year + 1, 1, 1) if month == 12 else dt.date(year, month + 1, 1)
    return first, nxt - dt.timedelta(days=1)


def parse_date(text: str, fmt: str) -> dt.date:
    """Parse a calendar date written in `fmt` (a date has no timezone, so none is attached)."""
    return dt.datetime.strptime(text, fmt).date()  # noqa: DTZ007
