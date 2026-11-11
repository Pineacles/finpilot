"""core.clock: timezone-aware time and calendar helpers."""

from __future__ import annotations

import datetime as dt
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

import pytest

from app.core import clock
from app.core.config import settings


@pytest.fixture
def frozen_utc(monkeypatch):
    def freeze(moment: dt.datetime) -> None:
        monkeypatch.setattr(clock, "utcnow", lambda: moment)

    return freeze


def test_utcnow_is_aware_utc():
    now = clock.utcnow()
    assert now.tzinfo is not None
    assert now.utcoffset() == dt.timedelta(0)


def test_today_uses_zurich_not_utc(frozen_utc):
    frozen_utc(dt.datetime(2026, 3, 31, 23, 30, tzinfo=dt.UTC))
    assert dt.datetime.now(dt.UTC).year >= 2026  # sanity: real clock untouched
    assert clock.today() == dt.date(2026, 4, 1)
    assert clock.today(ZoneInfo("UTC")) == dt.date(2026, 3, 31)
    assert clock.today(ZoneInfo("America/Los_Angeles")) == dt.date(2026, 3, 31)


def test_app_tz_follows_setting(monkeypatch):
    monkeypatch.setattr(settings, "APP_TIMEZONE", "Asia/Tokyo")
    assert clock.app_tz() == ZoneInfo("Asia/Tokyo")


def test_user_tz_falls_back_to_app_tz_for_unknown_zone():
    class _User:
        timezone = "Nowhere/Land"

    assert clock.user_tz(_User()) == clock.app_tz()  # type: ignore[arg-type]
    assert clock.tz_from_name(None) == clock.app_tz()
    assert clock.tz_from_name("UTC") == ZoneInfo("UTC")


def test_local_date_from_mail_header():
    header = "Tue, 31 Mar 2026 23:30:00 +0000"
    moment = parsedate_to_datetime(header)
    assert clock.local_date(moment) == dt.date(2026, 4, 1)
    assert clock.local_date(moment, ZoneInfo("UTC")) == dt.date(2026, 3, 31)
    # A header already carrying a local offset maps to the same instant.
    assert clock.local_date(parsedate_to_datetime("Wed, 01 Apr 2026 01:30:00 +0200")) == dt.date(2026, 4, 1)


def test_local_date_reads_naive_as_utc():
    assert clock.local_date(dt.datetime.fromisoformat("2026-03-31T23:30:00")) == dt.date(2026, 4, 1)


def test_month_bounds():
    assert clock.month_bounds(2026, 2) == (dt.date(2026, 2, 1), dt.date(2026, 2, 28))
    assert clock.month_bounds(2028, 2)[1] == dt.date(2028, 2, 29)
    assert clock.month_bounds(2026, 12) == (dt.date(2026, 12, 1), dt.date(2026, 12, 31))


def test_parse_date():
    assert clock.parse_date("31.03.26", "%d.%m.%y") == dt.date(2026, 3, 31)
