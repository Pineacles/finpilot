"""Reconcile the currency a user typed for a trade with the one the market quotes."""

import logging
from decimal import Decimal
from typing import Any

from app.services.market.currency import normalize_currency
from app.services.portfolio.errors import CurrencyMismatchError

logger = logging.getLogger(__name__)


def resolve_trade_currency(
    ticker: str,
    quote: dict[str, Any],
    currency: str,
    price: Decimal,
    trade_price: Decimal,
    fees: Decimal,
    confirm_currency: bool,
) -> tuple[str, Decimal, Decimal]:
    """Reconcile the user's currency with the quote's. Returns (trade_ccy,
    trade_price, fees) in major units.

    We never silently overwrite what the user typed: if the quote disagrees,
    the caller must confirm the override (confirm_currency=true). The quote
    currency is normalized, never upper-cased ("GBp".upper() would erase the
    subunit and turn pence into pounds). A subunit code in the user's currency
    also rescales a user-supplied price and fees, so stored trades are always
    major-currency denominated. Quote prices are already major-unit.
    """
    yf_ccy = normalize_currency(quote.get("currency") or "")[0]
    trade_ccy = ""
    if currency:
        trade_ccy, ccy_divisor = normalize_currency(currency)
        if price and ccy_divisor != 1:
            trade_price = trade_price / ccy_divisor
            fees = fees / ccy_divisor
    if yf_ccy and trade_ccy and trade_ccy != yf_ccy:
        if not confirm_currency:
            raise CurrencyMismatchError(ticker=ticker, user_currency=trade_ccy, quote_currency=yf_ccy)
        logger.info(
            "execute_trade: user confirmed currency override for %s: '%s' -> quote currency '%s'",
            ticker,
            trade_ccy,
            yf_ccy,
        )
        trade_ccy = yf_ccy
    elif not trade_ccy:
        trade_ccy = yf_ccy or "USD"
    return trade_ccy, trade_price, fees
