"""Daily closes: backfill when the stored series starts late, close dating, sparse fallback."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.models.portfolio import DailyClose
from app.services.market import daily_closes
from app.services.market.prices import _parse_quote
from app.services.portfolio import holding

TODAY = dt.date(2026, 11, 12)


@pytest.fixture(autouse=True)
def _fresh_memory():
    daily_closes._backfilled.clear()


def _feed(count, start=dt.date(2025, 11, 1)):
    return [
        {"date": (start + dt.timedelta(days=i)).isoformat(), "close": Decimal("100")} for i in range(count)
    ]


async def _rows(db, symbol):
    result = await db.execute(select(DailyClose).where(DailyClose.symbol == symbol))
    return {r.close_date: r for r in result.scalars().all()}


async def test_a_quote_row_before_the_first_view_does_not_block_the_backfill(db, monkeypatch):
    calls = []

    async def feed(sym, range="1y", interval="1d"):
        calls.append(range)
        return _feed(300)

    monkeypatch.setattr(daily_closes, "get_history", feed)
    monkeypatch.setattr(holding, "get_history", feed)
    await daily_closes.record_quote_closes(
        db,
        {
            "ZZTEST": {
                "price": Decimal("101"),
                "currency": "USD",
                "as_of": dt.datetime(2026, 11, 11, 20, tzinfo=dt.UTC),
                "market_time": dt.datetime(2026, 11, 11, 20, tzinfo=dt.UTC),
            }
        },
    )
    series = await holding._series(db, "ZZTEST", "USD", "1Y", [], Decimal("101"), TODAY)
    assert series["source"] == "closes" and len(series["points"]) > 250
    assert calls == ["5y"]
    # asked once: a second view does not call the feed again
    await holding._series(db, "ZZTEST", "USD", "1Y", [], Decimal("101"), TODAY)
    assert calls == ["5y"]


async def test_a_failed_backfill_is_retried_at_most_hourly(db, monkeypatch):
    calls = []
    clock = [1000.0]

    async def nothing(sym, range="1y", interval="1d"):
        calls.append(range)
        return []

    monkeypatch.setattr(daily_closes, "get_history", nothing)
    monkeypatch.setattr(daily_closes.time, "monotonic", lambda: clock[0])
    since = dt.date(2026, 1, 1)
    await daily_closes.ensure_backfilled(db, "NOPE", "USD", since)
    await daily_closes.ensure_backfilled(db, "NOPE", "USD", since)
    assert calls == ["5y"]
    clock[0] += 3601
    await daily_closes.ensure_backfilled(db, "NOPE", "USD", since)
    assert calls == ["5y", "5y"]


async def test_no_backfill_when_the_stored_series_reaches_the_range_start(db, monkeypatch):
    calls = []

    async def feed(sym, range="1y", interval="1d"):
        calls.append(range)
        return _feed(10)

    monkeypatch.setattr(daily_closes, "get_history", feed)
    await daily_closes.store_closes(db, "OLD", "USD", [(dt.date(2026, 1, 1), Decimal("5"))], "feed")
    await daily_closes.ensure_backfilled(db, "OLD", "USD", dt.date(2026, 3, 1))
    assert calls == []


async def test_a_backfill_replaces_quote_rows_of_past_days_but_not_today(db, monkeypatch):
    today = dt.datetime.now(dt.UTC).date()
    past = today - dt.timedelta(days=3)

    async def feed(sym, range="1y", interval="1d"):
        return [
            {"date": past.isoformat(), "close": Decimal("99")},
            {"date": today.isoformat(), "close": Decimal("1")},
        ]

    monkeypatch.setattr(daily_closes, "get_history", feed)
    stamp = dt.datetime.combine(past, dt.time(9), tzinfo=dt.UTC)
    await daily_closes.record_quote_closes(
        db, {"QQ": {"price": Decimal("95"), "currency": "USD", "as_of": stamp, "market_time": stamp}}
    )
    stamp = dt.datetime.combine(today, dt.time(9), tzinfo=dt.UTC)
    await daily_closes.record_quote_closes(
        db, {"QQ": {"price": Decimal("98"), "currency": "USD", "as_of": stamp, "market_time": stamp}}
    )
    await daily_closes.backfill(db, "QQ", "USD")
    rows = await _rows(db, "QQ")
    assert (rows[past].close, rows[past].source) == (Decimal("99"), "feed")
    assert (rows[today].close, rows[today].source) == (Decimal("98"), "quote")


async def test_close_dating_uses_the_market_time(db):
    saturday = dt.datetime(2026, 11, 14, 10, tzinfo=dt.UTC)
    friday_close = dt.datetime(2026, 11, 13, 21, tzinfo=dt.UTC)
    await daily_closes.record_quote_closes(
        db,
        {
            # fetched on Saturday, last traded Friday: Friday's close
            "STOCK": {
                "price": Decimal("50"),
                "currency": "USD",
                "as_of": saturday,
                "market_time": friday_close,
            },
            # a stored quote with no market time, fetched on a Saturday: no row
            "STORED": {"price": Decimal("50"), "currency": "USD", "as_of": saturday},
            # a market that trades on Saturday keeps Saturday
            "CRYPTO": {"price": Decimal("50"), "currency": "USD", "as_of": saturday, "market_time": saturday},
        },
    )
    assert list(await _rows(db, "STOCK")) == [dt.date(2026, 11, 13)]
    assert await _rows(db, "STORED") == {}
    assert list(await _rows(db, "CRYPTO")) == [dt.date(2026, 11, 14)]


def test_a_live_quote_carries_its_market_time():
    meta = {
        "currency": "USD",
        "regularMarketPrice": 50,
        "chartPreviousClose": 49,
        "regularMarketTime": 1763067600,  # Thu 2026-11-13 21:00 UTC
        "gmtoffset": -18000,
    }
    quote = _parse_quote("AAA", meta)
    assert quote["market_time"] == dt.datetime.fromtimestamp(1763067600, tz=dt.UTC)
    assert quote["exchange_gmtoffset"] == -18000
    assert daily_closes.market_day(quote) == (quote["market_time"] - dt.timedelta(hours=5)).date()


async def test_a_sparse_stored_series_falls_back_to_the_feed(db, monkeypatch):
    async def feed(sym, range="1y", interval="1d"):
        return _feed(40, start=dt.date(2026, 10, 1))

    async def nothing(sym, range="1y", interval="1d"):
        return []

    monkeypatch.setattr(holding, "get_history", feed)
    monkeypatch.setattr(daily_closes, "get_history", nothing)
    await daily_closes.store_closes(db, "SPARSE", "USD", [(dt.date(2026, 11, 10), Decimal("7"))], "feed")
    series = await holding._series(db, "SPARSE", "USD", "1M", [], Decimal("7"), TODAY)
    assert series["source"] == "market" and len(series["points"]) == 40
