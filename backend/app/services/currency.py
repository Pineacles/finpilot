"""Currency normalization helpers for subunit (minor) currency codes.

Some exchanges quote prices in subunit currencies (e.g. London Stock Exchange
quotes in pence 'GBp', 1/100 of GBP). yfinance returns these as-is, so we
must normalize before FX conversion or storing to DB.
"""

from decimal import Decimal

from app.core.money import to_decimal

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
