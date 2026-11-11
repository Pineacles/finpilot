"""Broker instrument identifiers -> the price feed's ticker (pure).

A broker writes "AAPL:xnas" (symbol, colon, exchange id) or only an ISIN. The price feed
(Yahoo) wants "AAPL", "SHEL.L", "NESN.SW". The rule, in order:

1. An explicit per-user override for the symbol, then for the ISIN, wins. It names a ticker,
   or says the instrument has no public quote ("manual": priced by hand, never fetched).
2. "BASE:exchange": the exchange id is looked up in EXCHANGE_SUFFIX (data, below). An id that
   is not in the table is NOT guessed: the instrument stays unresolved.
3. A plain symbol that is a valid ticker is used as written (upper-cased).
4. Anything else, an ISIN alone included, is unresolved: the preview lists it and the user
   adds an override.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal

from pydantic import BaseModel

from app.services.market.yahoo import is_valid_ticker

# Exchange id (lower case, the MIC code brokers append after the colon) -> ticker suffix.
EXCHANGE_SUFFIX: dict[str, str] = {
    # United States
    "xnas": "", "xnys": "", "xase": "", "arcx": "", "bats": "", "xnms": "", "xngs": "", "xncm": "",
    "otcm": "", "otcq": "", "pink": "",
    # Canada, Latin America
    "xtse": ".TO", "xtsx": ".V", "xcnq": ".CN", "xmex": ".MX", "bvmf": ".SA",
    # United Kingdom, Ireland
    "xlon": ".L", "xdub": ".IR",
    # Germany, Switzerland, Austria
    "xetr": ".DE", "xfra": ".F", "xstu": ".SG", "xham": ".HM", "xdus": ".DU", "xber": ".BE", "xmun": ".MU",
    "xswx": ".SW", "xvtx": ".SW", "xwbo": ".VI",
    # Euronext and the rest of Europe
    "xpar": ".PA", "xams": ".AS", "xbru": ".BR", "xlis": ".LS", "xmil": ".MI", "xmad": ".MC", "xath": ".AT",
    "xsto": ".ST", "xhel": ".HE", "xcse": ".CO", "xosl": ".OL", "xice": ".IC", "xwar": ".WA", "xpra": ".PR",
    "xbud": ".BD", "xist": ".IS",
    # Asia and Pacific
    "xtks": ".T", "xhkg": ".HK", "xses": ".SI", "xasx": ".AX", "xnze": ".NZ", "xkrx": ".KS", "xkos": ".KQ",
    "xshg": ".SS", "xshe": ".SZ", "xtai": ".TW", "xbom": ".BO", "xnse": ".NS",
    # Middle East, Africa
    "xtae": ".TA", "xjse": ".JO",
}  # fmt: skip


class SymbolOverride(BaseModel, frozen=True):
    ticker: str  # the price-feed ticker, or the local symbol of a manually priced holding
    manual: bool = False  # no public quote: priced by hand


class Resolution(BaseModel, frozen=True):
    status: Literal["resolved", "manual", "unresolved"]
    ticker: str | None = None
    via: str = ""  # override | exchange | plain | none
    key: str  # what to override: the broker symbol, else the ISIN
    reason: str | None = None  # why it is unresolved, safe to show


def override_key(symbol: str | None, isin: str | None) -> str:
    return (symbol or isin or "").strip().upper()


def split_broker_symbol(raw: str) -> tuple[str, str | None]:
    """("AAPL", "xnas") for "AAPL:xnas"; the exchange is None for a plain symbol."""
    base, sep, exchange = raw.strip().rpartition(":")
    if not sep:
        return raw.strip(), None
    return base.strip(), exchange.strip().lower()


def _from_override(over: SymbolOverride, key: str) -> Resolution:
    ticker = over.ticker.strip().upper()
    return Resolution(status="manual" if over.manual else "resolved", ticker=ticker, via="override", key=key)


def resolve_symbol(
    symbol: str | None, isin: str | None, overrides: Mapping[str, SymbolOverride] | None = None
) -> Resolution:
    """Map one instrument. Never guesses: see the module docstring for the rule."""
    key = override_key(symbol, isin)
    table = overrides or {}
    for candidate in (override_key(symbol, None), override_key(None, isin)):
        if candidate and candidate in table:
            return _from_override(table[candidate], key)
    if symbol:
        base, exchange = split_broker_symbol(symbol)
        if exchange is not None:
            if exchange not in EXCHANGE_SUFFIX:
                return Resolution(
                    status="unresolved", via="none", key=key, reason=f"unknown exchange '{exchange[:12]}'"
                )
            ticker = base.upper().replace(".", "-").replace(" ", "-") + EXCHANGE_SUFFIX[exchange]
            via = "exchange"
        else:
            ticker, via = base.upper(), "plain"
        if is_valid_ticker(ticker):
            return Resolution(status="resolved", ticker=ticker, via=via, key=key)
        return Resolution(
            status="unresolved", via="none", key=key, reason="not a ticker the price feed accepts"
        )
    return Resolution(
        status="unresolved", via="none", key=key, reason="no symbol, only an ISIN: add an override"
    )
