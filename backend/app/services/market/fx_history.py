"""Historical exchange rates: daily closes of Yahoo pair symbols, cached in the process.

Used by the value timeline so every date is converted at that date's rate. The cache is
in memory (a restart refetches); the `quotes` table keeps only the latest price per symbol.
"""

import logging
import time
from bisect import bisect_right
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from app.core.money import quantize_to, to_decimal
from app.services.market.currency import normalize_currency
from app.services.market.yahoo import chart_get, describe_error

logger = logging.getLogger(__name__)

HISTORY_TTL = 3600.0


class DatedSeries:
    """A dated series with "exact date, else nearest earlier" lookups (binary search)."""

    def __init__(self, data: dict[str, Decimal]) -> None:
        self.dates = sorted(data)
        self.values = [data[d] for d in self.dates]

    def at(self, day: str) -> tuple[Decimal | None, bool]:
        """(value, exact). Value is None when nothing is dated on or before `day`."""
        i = bisect_right(self.dates, day)
        if i == 0:
            return None, False
        return self.values[i - 1], self.dates[i - 1] == day


_cache: dict[tuple[str, str], tuple[float, dict[str, Decimal]]] = {}


def _parse_closes(payload: dict[str, Any]) -> dict[str, Decimal]:
    result = payload["chart"]["result"][0]
    closes = result["indicators"]["quote"][0].get("close", [])
    out: dict[str, Decimal] = {}
    for ts, close in zip(result.get("timestamp", []), closes, strict=False):
        if close is not None and to_decimal(close) > 0:
            day = datetime.fromtimestamp(ts, tz=UTC).date().isoformat()
            out[day] = quantize_to(to_decimal(close), "0.00000001")
    return out


async def _fetch_pair_history(pair: str, range_: str) -> dict[str, Decimal]:
    cached = _cache.get((pair, range_))
    if cached and time.monotonic() - cached[0] < HISTORY_TTL:
        return cached[1]
    try:
        resp = await chart_get(pair, {"interval": "1d", "range": range_}, timeout_s=15)
        data = _parse_closes(resp.json()) if resp.status_code == 200 else {}
    except Exception as e:
        logger.warning("FX history fetch failed for %s: %s", pair, describe_error(e))
        return {}
    if data:
        _cache[(pair, range_)] = (time.monotonic(), data)
    return data


async def get_fx_history(from_ccy: str, to_ccy: str, range: str = "1y") -> dict[str, Decimal]:
    """ISO date -> multiplier converting `from_ccy` into `to_ccy` on that date.

    Empty when the pair (or its reverse) has no history: callers then fall back to a current
    rate and say so. Weekends and holidays are absent; callers take the nearest earlier date.
    """
    src, dst = normalize_currency(from_ccy)[0], normalize_currency(to_ccy)[0]
    if src == dst:
        return {}
    direct = await _fetch_pair_history(f"{src}{dst}=X", range)
    if direct:
        return direct
    reverse = await _fetch_pair_history(f"{dst}{src}=X", range)
    return {day: quantize_to(Decimal(1) / rate, "0.00000001") for day, rate in reverse.items()}
