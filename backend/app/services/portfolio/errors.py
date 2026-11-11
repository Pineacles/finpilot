"""Domain errors and the ticker-suffix hint shared by the portfolio services."""

from decimal import Decimal

# Best-effort hint for "you probably meant the listing on this exchange"
# when a trade's user-supplied currency doesn't match the ticker's quote
# currency. Not exhaustive, just a nudge, shown alongside the raw mismatch.
TICKER_SUFFIX_HINTS: dict[str, str] = {
    "GBP": ".L",  # London Stock Exchange
    "EUR": ".DE",  # Frankfurt (common default; actual exchange varies)
    "CHF": ".SW",  # SIX Swiss Exchange  # allow-chf-literal: market data
    "CAD": ".TO",  # Toronto
    "AUD": ".AX",  # ASX
    "HKD": ".HK",  # Hong Kong
    "JPY": ".T",  # Tokyo
    "SEK": ".ST",  # Stockholm
    "NOK": ".OL",  # Oslo
    "DKK": ".CO",  # Copenhagen
    "SGD": ".SI",  # Singapore
    "KRW": ".KS",  # Korea
}


def suggest_ticker_suffix(ticker: str, quote_currency: str) -> str | None:
    """Best-effort 'you probably meant TICKER.XX' suggestion for a currency
    mismatch. Returns None if we don't have a hint or the ticker already
    carries that suffix."""
    suffix = TICKER_SUFFIX_HINTS.get(quote_currency.upper())
    if not suffix or ticker.upper().endswith(suffix):
        return None
    return f"{ticker}{suffix}"


class PositionNotFoundError(Exception):
    def __init__(self, position_id: str):
        self.position_id = position_id
        super().__init__(f"Position not found: {position_id}")


class TradeNotFoundError(Exception):
    def __init__(self, trade_id: str):
        self.trade_id = trade_id
        super().__init__(f"Trade not found: {trade_id}")


class InsufficientCashError(Exception):
    def __init__(self, available: Decimal, needed: Decimal | None = None, currency: str | None = None):
        self.available = available
        self.needed = needed
        self.currency = currency
        super().__init__("Insufficient cash")


class InsufficientSharesError(Exception):
    def __init__(self, available: Decimal):
        self.available = available
        super().__init__("Insufficient shares")


class InvalidTickerError(Exception):
    def __init__(self, ticker: str):
        self.ticker = ticker
        super().__init__(f"Ticker not found: {ticker}")


class CurrencyMismatchError(Exception):
    """Raised by execute_trade when the user-supplied currency doesn't match
    the ticker's live quote currency and the caller hasn't confirmed the
    override. We never silently overwrite the user's input."""

    def __init__(self, ticker: str, user_currency: str, quote_currency: str):
        self.ticker = ticker
        self.user_currency = user_currency
        self.quote_currency = quote_currency
        super().__init__(
            f"Currency mismatch for {ticker}: entered {user_currency}, quote is in {quote_currency}"
        )


class FxRateUnavailableError(Exception):
    def __init__(self, from_ccy: str, to_ccy: str):
        self.from_ccy = from_ccy
        self.to_ccy = to_ccy
        super().__init__(f"Exchange rate unavailable for {from_ccy}->{to_ccy}")
