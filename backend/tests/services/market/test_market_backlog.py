"""Backlog fixes in services/market: validated symbols, consistent subunit quotes, batch watchlist."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from unittest.mock import patch

import httpx
import pytest
import respx

from app.models.portfolio import Quote
from app.models.watchlist import WatchlistItem
from app.services.market import classification, quote_store, watchlist
from app.services.market import yahoo as yahoo_mod

CHART = "https://query1.finance.yahoo.com/v8/finance/chart/"


@pytest.mark.parametrize("bad", ["A/B", "../v7/finance/quote", "AAPL?x=1", "A#B", "A%2FB", " ", ""])
async def test_quote_type_lookup_refuses_unvalidated_symbols_without_http(bad):
    with respx.mock(assert_all_called=False) as router:
        route = router.route().mock(return_value=httpx.Response(200, json={}))
        assert await classification._fetch_quote_type_from_yahoo(bad) is None
    assert not route.called


@pytest.mark.parametrize("bad", ["A/B", "../x", "A?b", "A b"])
async def test_chart_get_refuses_bad_symbols(bad):
    with respx.mock(assert_all_called=False) as router:
        route = router.route().mock(return_value=httpx.Response(200, json={}))
        with pytest.raises(ValueError):
            await yahoo_mod.chart_get(bad, {})
    assert not route.called


async def test_chart_get_percent_encodes_the_path_segment():
    seen: list[str] = []

    def capture(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.raw_path.decode().split("?")[0])
        return httpx.Response(200, json={})

    with respx.mock(assert_all_called=False) as router:
        router.route().mock(side_effect=capture)
        await yahoo_mod.chart_get("CHFEUR=X", {})
        await yahoo_mod.chart_get("^GSPC", {})
    assert seen == ["/v8/finance/chart/CHFEUR%3DX", "/v8/finance/chart/%5EGSPC"]


def _gbp_quote() -> dict:
    return {
        "price": Decimal("33.405"),
        "currency": "GBP",
        "quoted_currency": "GBp",
        "quoted_price": Decimal("3340.5"),
        "change": Decimal("0.5"),  # 0.50 GBP = 50 pence, major units as _parse_quote produces
        "change_pct": Decimal("1.5"),
        "as_of": dt.datetime(2026, 4, 1, tzinfo=dt.UTC),
    }


async def test_store_quote_keeps_price_and_change_in_the_same_unit(db):
    await quote_store.store_quote(db, "SHEL.L", _gbp_quote())
    row = await db.get(Quote, "SHEL.L")
    assert row is not None
    await db.refresh(row)
    assert row.currency == "GBp"
    assert row.price == Decimal("3340.500000")
    assert row.change == Decimal("50.000000")  # pence, like the price


async def test_quote_from_row_converts_price_and_change_to_major_together(db):
    await quote_store.store_quote(db, "SHEL.L", _gbp_quote())
    row = await db.get(Quote, "SHEL.L")
    assert row is not None
    await db.refresh(row)
    q = quote_store.quote_from_row(row, failed=False)
    assert q["price"] == Decimal("33.405")
    assert q["change"] == Decimal("0.5")
    assert q["prev_close"] == Decimal("32.905")


async def test_watchlist_uses_one_batch_call(db, user_id):
    for sym in ("AAA", "BBB", "CCC"):
        db.add(WatchlistItem(user_id=user_id, symbol=sym, added_at=dt.datetime(2026, 1, 1, tzinfo=dt.UTC)))
    await db.commit()
    quotes = {"AAA": {"price": 1, "currency": "USD", "name": "A"}, "BBB": {"price": 2, "currency": "USD"}}

    async def fake_batch(symbols, **kwargs):
        calls.append(list(symbols))
        return quotes

    calls: list[list[str]] = []
    with (
        patch("app.services.market.watchlist.get_quotes_batch", side_effect=fake_batch),
        patch("app.services.market.watchlist.get_quote", side_effect=AssertionError("one at a time")),
    ):
        items = await watchlist.list_watchlist(db, user_id)
    assert len(calls) == 1
    assert sorted(calls[0]) == ["AAA", "BBB", "CCC"]
    by_symbol = {i["symbol"]: i for i in items}
    assert by_symbol["AAA"]["price"] == 1
    assert by_symbol["CCC"]["quote_unavailable"] is True
