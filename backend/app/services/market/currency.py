"""Currency helpers: subunit (minor) code normalization and exchange rates.

Some exchanges quote prices in subunit currencies (e.g. London Stock Exchange
quotes in pence 'GBp', 1/100 of GBP). Yahoo returns these as-is, so we
must normalize before FX conversion or storing to DB.
"""

import logging
import time
from decimal import Decimal
from typing import Any

from app.core.money import to_decimal
from app.services.market.yahoo import chart_get, describe_error

logger = logging.getLogger(__name__)

# Subunit (minor) currency codes that equal a fraction of a major currency
# Format: raw_code -> (major_code, divisor)
SUBUNIT_MAP: dict[str, tuple[str, Decimal]] = {
    "GBp": ("GBP", Decimal(100)),  # LSE pence
    "GBX": ("GBP", Decimal(100)),  # alternate LSE pence code
    "ZAC": ("ZAR", Decimal(100)),  # JSE (Johannesburg) cents
    "ILA": ("ILS", Decimal(100)),  # TASE (Tel Aviv) agorot
    "KWF": ("KWD", Decimal(1000)),  # Kuwait fils (KWD has 3 decimal places)
}


def normalize_currency(raw_ccy: str) -> tuple[str, Decimal]:
    """Return (major_ccy, divisor) for a currency code.

    Examples:
        normalize_currency('GBp') -> ('GBP', Decimal(100))
        normalize_currency('USD') -> ('USD', Decimal(1))
        normalize_currency('gbp') -> ('GBP', Decimal(1))  # lowercase major, not a subunit
    """
    if raw_ccy in SUBUNIT_MAP:
        return SUBUNIT_MAP[raw_ccy]
    return raw_ccy.upper(), Decimal(1)


def normalize_price(price: Decimal | int | float | str, raw_ccy: str) -> tuple[Decimal, str]:
    """Convert a subunit price to major currency units.

    Returns (normalized_price, major_currency_code).

    Examples:
        normalize_price(3340.5, 'GBp') -> (33.405, 'GBP')
        normalize_price(89.84, 'USD')  -> (89.84, 'USD')
    """
    major, div = normalize_currency(raw_ccy)
    return to_decimal(price) / div, major


# ── Exchange rates (Yahoo "XXXYYY=X" pairs) ──────────────────────

_fx_cache: dict[str, dict[str, Any]] = {}
FX_CACHE_TTL = 300  # 5 minutes


async def _fetch_pair_rate(pair: str) -> Decimal | None:
    """Live rate for one Yahoo pair symbol; None (logged) on any failure."""
    try:
        resp = await chart_get(pair, {"interval": "1d", "range": "1d"})
        if resp.status_code == 200:
            return to_decimal(resp.json()["chart"]["result"][0]["meta"]["regularMarketPrice"])
        logger.warning("FX rate fetch failed for %s: HTTP %s", pair, resp.status_code)
    except Exception as e:
        logger.warning("FX rate fetch failed for %s: %s", pair, describe_error(e))
    return None


async def get_fx_rate(from_ccy: str, to_ccy: str) -> Decimal | None:
    """Get exchange rate. Returns multiplier to convert from_ccy to to_ccy,
    or None if it could not be determined this request.

    Callers MUST treat None as "unknown": either use get_cached_fx_rate()
    for a best-effort stale value (and surface a warning that it's stale),
    or exclude the affected amount from base-currency totals with a warning
    naming the affected symbol(s). Never substitute 1.0.

    Subunit codes (GBp, ZAC, etc.) are automatically promoted to their major
    currency before the FX lookup; callers need not pre-normalize.
    """
    from_ccy, _ = normalize_currency(from_ccy)
    to_ccy, _ = normalize_currency(to_ccy)

    if from_ccy == to_ccy:
        return Decimal(1)

    pair = f"{from_ccy}{to_ccy}=X"
    cached = _fx_cache.get(pair)
    if cached and time.time() - cached["fetched_at"] < FX_CACHE_TTL:
        rate: Decimal = cached["rate"]
        return rate

    live = await _fetch_pair_rate(pair)
    if live is not None:
        _fx_cache[pair] = {"rate": live, "fetched_at": time.time()}
        return live

    # Some crosses are only listed in one direction on Yahoo: try the reverse
    # pair, still an honest, fresh computation.
    reverse_pair = f"{to_ccy}{from_ccy}=X"
    cached_rev = _fx_cache.get(reverse_pair)
    if cached_rev and time.time() - cached_rev["fetched_at"] < FX_CACHE_TTL and cached_rev["rate"]:
        return Decimal(1) / Decimal(cached_rev["rate"])

    live_rev = await _fetch_pair_rate(reverse_pair)
    if live_rev is not None:
        _fx_cache[reverse_pair] = {"rate": live_rev, "fetched_at": time.time()}
        return Decimal(1) / live_rev if live_rev else None
    return None


def get_cached_fx_rate_dated(from_ccy: str, to_ccy: str) -> tuple[Decimal, float] | None:
    """Like `get_cached_fx_rate`, with the epoch seconds the rate was fetched at."""
    from_ccy, _ = normalize_currency(from_ccy)
    to_ccy, _ = normalize_currency(to_ccy)
    if from_ccy == to_ccy:
        return None
    cached = _fx_cache.get(f"{from_ccy}{to_ccy}=X")
    if cached:
        return cached["rate"], cached["fetched_at"]
    cached_rev = _fx_cache.get(f"{to_ccy}{from_ccy}=X")
    if cached_rev and cached_rev["rate"]:
        return Decimal(1) / Decimal(cached_rev["rate"]), cached_rev["fetched_at"]
    return None


def get_cached_fx_rate(from_ccy: str, to_ccy: str) -> Decimal | None:
    """Best-effort *stale* FX rate lookup, ignoring TTL: a fallback for when
    get_fx_rate() returns None. Returns None if this pair (or its reverse)
    has never been successfully fetched in this process's lifetime.

    Callers that use this MUST surface a warning that the rate may be stale;
    this function does not do that itself.
    """
    from_ccy, _ = normalize_currency(from_ccy)
    to_ccy, _ = normalize_currency(to_ccy)
    if from_ccy == to_ccy:
        return Decimal(1)

    cached = _fx_cache.get(f"{from_ccy}{to_ccy}=X")
    if cached:
        rate: Decimal = cached["rate"]
        return rate

    cached_rev = _fx_cache.get(f"{to_ccy}{from_ccy}=X")
    if cached_rev and cached_rev["rate"]:
        return Decimal(1) / Decimal(cached_rev["rate"])

    return None
