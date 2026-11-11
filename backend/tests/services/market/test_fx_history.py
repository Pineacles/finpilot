"""Historical FX rates from the price feed: parsing, reverse pair, caching, failure."""

from __future__ import annotations

from decimal import Decimal

import httpx
import pytest
import respx

from app.services.market import fx_history

CHART = "https://query1.finance.yahoo.com/v8/finance/chart/"
DAY = 86400
T0 = 1775001600  # 2026-04-01 00:00 UTC


def _payload(closes):
    return {
        "chart": {
            "result": [
                {
                    "timestamp": [T0 + i * DAY for i in range(len(closes))],
                    "indicators": {"quote": [{"close": closes}]},
                }
            ]
        }
    }


@pytest.fixture(autouse=True)
def _clean():
    fx_history._cache.clear()
    yield
    fx_history._cache.clear()


async def test_direct_pair_history_by_date():
    with respx.mock() as router:
        router.get(CHART + "USDCHF%3DX").mock(
            return_value=httpx.Response(200, json=_payload([0.9, None, 0.95]))
        )
        data = await fx_history.get_fx_history("USD", "CHF", "1mo")
    assert data == {"2026-04-01": Decimal("0.9"), "2026-04-03": Decimal("0.95")}


async def test_reverse_pair_is_inverted():
    with respx.mock() as router:
        router.get(CHART + "USDCHF%3DX").mock(return_value=httpx.Response(404))
        router.get(CHART + "CHFUSD%3DX").mock(return_value=httpx.Response(200, json=_payload([2.0])))
        data = await fx_history.get_fx_history("USD", "CHF")
    assert data == {"2026-04-01": Decimal("0.5")}


async def test_result_is_cached_and_failures_are_empty():
    with respx.mock() as router:
        route = router.get(CHART + "EURCHF%3DX").mock(return_value=httpx.Response(200, json=_payload([0.95])))
        await fx_history.get_fx_history("EUR", "CHF")
        await fx_history.get_fx_history("EUR", "CHF")
        assert route.call_count == 1
        router.get(CHART + "GBPCHF%3DX").mock(side_effect=httpx.ConnectError("down"))
        router.get(CHART + "CHFGBP%3DX").mock(side_effect=httpx.ConnectError("down"))
        assert await fx_history.get_fx_history("GBP", "CHF") == {}


async def test_same_currency_and_subunit_codes():
    assert await fx_history.get_fx_history("CHF", "CHF") == {}
    with respx.mock() as router:
        route = router.get(CHART + "GBPCHF%3DX").mock(return_value=httpx.Response(200, json=_payload([1.1])))
        await fx_history.get_fx_history("GBp", "CHF")
        assert route.called
