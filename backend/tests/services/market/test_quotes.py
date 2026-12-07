"""Yahoo quotes: bounded concurrent batches, the `quotes` table as a cache,
stale fallback, and log hygiene. HTTP is mocked with respx; nothing hits the network."""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import time
from decimal import Decimal

import httpx
import pytest
import respx

from app.models.portfolio import Quote
from app.services.market import prices
from app.services.market.yahoo import MAX_CONCURRENCY

CHART = "https://query1.finance.yahoo.com/v8/finance/chart/"


def _payload(price: float = 100.0, currency: str = "USD") -> dict:
    return {
        "chart": {
            "result": [
                {
                    "meta": {
                        "currency": currency,
                        "regularMarketPrice": price,
                        "chartPreviousClose": price - 1,
                        "shortName": "Test Corp",
                    }
                }
            ]
        }
    }


@pytest.fixture(autouse=True)
def _clean_memory_cache():
    prices._price_cache.clear()
    yield
    prices._price_cache.clear()


async def test_batch_is_concurrent():
    delay = 0.3
    symbols = ["AAA", "BBB", "CCC", "DDD"]

    async def slow(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(delay)
        return httpx.Response(200, json=_payload())

    with respx.mock(assert_all_called=False) as router:
        for sym in symbols:
            router.get(CHART + sym).mock(side_effect=slow)
        started = time.perf_counter()
        result = await prices.get_quotes_batch(symbols)
        elapsed = time.perf_counter() - started

    assert set(result) == set(symbols)
    assert elapsed < delay * len(symbols) * 0.6  # sequential would be 1.2 s


async def test_batch_never_exceeds_the_concurrency_bound():
    in_flight = 0
    peak = 0

    async def tracked(request: httpx.Request) -> httpx.Response:
        nonlocal in_flight, peak
        in_flight += 1
        peak = max(peak, in_flight)
        await asyncio.sleep(0.05)
        in_flight -= 1
        return httpx.Response(200, json=_payload())

    symbols = [f"S{i}" for i in range(12)]
    with respx.mock(assert_all_called=False) as router:
        for sym in symbols:
            router.get(CHART + sym).mock(side_effect=tracked)
        result = await prices.get_quotes_batch(symbols)

    assert len(result) == 12
    assert peak == MAX_CONCURRENCY


async def test_quote_cache_survives_restart(db):
    """A fresh row in `quotes` is served without any HTTP request."""
    now = dt.datetime.now(dt.UTC)
    db.add(Quote(symbol="AAPL", price=Decimal("123.45"), currency="USD", as_of=now, fetched_at=now))
    await db.flush()

    with respx.mock(assert_all_called=False) as router:
        route = router.get(CHART + "AAPL").mock(return_value=httpx.Response(500))
        result = await prices.get_quotes_batch(["AAPL"], db=db)
        single = await prices.get_quote("AAPL", db=db)

    assert not route.called
    assert result["AAPL"]["price"] == Decimal("123.45")
    assert result["AAPL"]["quote_fetch_failed"] is False
    assert single is not None
    assert single["price"] == Decimal("123.45")


async def test_fetched_quote_is_written_to_the_table(db):
    with respx.mock() as router:
        router.get(CHART + "MSFT").mock(return_value=httpx.Response(200, json=_payload(250.0)))
        result = await prices.get_quotes_batch(["MSFT"], db=db)

    assert result["MSFT"]["quote_fetch_failed"] is False
    row = await db.get(Quote, "MSFT")
    assert row is not None
    await db.refresh(row)
    assert row.price == Decimal("250.000000")


async def test_failed_fetch_falls_back_to_stored_row_flagged_stale(db):
    old = dt.datetime.now(dt.UTC) - dt.timedelta(hours=2)
    db.add(Quote(symbol="AAPL", price=Decimal("99"), currency="USD", as_of=old, fetched_at=old))
    await db.flush()

    with respx.mock() as router:
        router.get(CHART + "AAPL").mock(return_value=httpx.Response(503))
        result = await prices.get_quotes_batch(["AAPL"], db=db)

    assert result["AAPL"]["quote_fetch_failed"] is True
    assert result["AAPL"]["price"] == Decimal("99")
    assert result["AAPL"]["as_of"] == old


async def test_failed_fetch_without_any_cache_is_missing():
    with respx.mock() as router:
        router.get(CHART + "NOPE").mock(side_effect=httpx.ConnectError("boom"))
        assert await prices.get_quotes_batch(["NOPE"]) == {}


async def test_failure_log_does_not_leak_the_request_url(caplog):
    secret_url = "https://query1.finance.yahoo.com/v8/finance/chart/LEAK?token=abc123"
    with respx.mock() as router:
        router.get(CHART + "LEAK").mock(side_effect=httpx.ConnectError(f"failed {secret_url}"))
        with caplog.at_level(logging.WARNING):
            assert await prices.get_quote("LEAK") is None

    assert "abc123" not in caplog.text
    assert "token" not in caplog.text


def _five_days(closes: list[float | None], before_range: float) -> dict:
    """A range=5d chart: chartPreviousClose is the close BEFORE the five days, not yesterday's."""
    return {
        "chart": {
            "result": [
                {
                    "meta": {
                        "currency": "USD",
                        "regularMarketPrice": closes[-1],
                        "chartPreviousClose": before_range,
                        "shortName": "Test Corp",
                    },
                    "indicators": {"quote": [{"close": closes}]},
                }
            ]
        }
    }


async def test_one_day_change_is_against_the_previous_session_not_the_range_start():
    payload = _five_days([295.16, 299.98, 291.63, 291.71, 285.39], before_range=274.96)
    with respx.mock() as router:
        router.get(CHART + "GOOGL").mock(return_value=httpx.Response(200, json=payload))
        quote = await prices.get_quote("GOOGL")

    assert quote is not None
    assert quote["prev_close"] == Decimal("291.71")
    assert round(quote["change_pct"], 2) == Decimal("-2.17")


async def test_one_day_change_skips_sessions_without_a_close():
    payload = _five_days([16.77, 15.47, None, 15.33], before_range=17.85)
    with respx.mock() as router:
        router.get(CHART + "XIACY").mock(return_value=httpx.Response(200, json=payload))
        quote = await prices.get_quote("XIACY")

    assert quote is not None
    assert quote["prev_close"] == Decimal("15.47")


async def test_one_day_change_falls_back_to_the_chart_previous_close_with_one_session():
    payload = _five_days([100.0], before_range=98.0)
    with respx.mock() as router:
        router.get(CHART + "NEW").mock(return_value=httpx.Response(200, json=payload))
        quote = await prices.get_quote("NEW")

    assert quote is not None
    assert quote["prev_close"] == Decimal("98")
