"""Money arithmetic: exact `Decimal` everywhere, never float.

Rounding is ROUND_HALF_UP. `MoneyOut` serializes to a JSON number so the
existing frontend keeps working; all arithmetic stays `Decimal`.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Annotated, Any

from pydantic import AfterValidator, BeforeValidator, PlainSerializer

from app.core.config import settings

ZERO = Decimal(0)

# ISO 4217 currencies without minor units, and the three-decimal ones.
_ZERO_DECIMAL = frozenset({"JPY", "KRW", "VND", "CLP", "ISK", "UGX", "XAF", "XOF", "XPF"})
_THREE_DECIMAL = frozenset({"BHD", "JOD", "KWD", "OMR", "TND"})


# ISO 4217 active codes (no funds codes, no XXX/XTS test codes), as one text block.
_ISO_4217_TEXT = """
AED AFN ALL AMD ANG AOA ARS AUD AWG AZN BAM BBD BDT BGN BHD BIF BMD BND BOB BRL BSD BTN BWP BYN BZD
CAD CDF CHF CLP CNY COP CRC CUP CVE CZK DJF DKK DOP DZD EGP ERN ETB EUR FJD FKP GBP GEL GHS GIP GMD GNF
GTQ GYD HKD HNL HTG HUF IDR ILS INR IQD IRR ISK JMD JOD JPY KES KGS KHR KMF KPW KRW KWD KYD KZT LAK LBP
LKR LRD LSL LYD MAD MDL MGA MKD MMK MNT MOP MRU MUR MVR MWK MXN MYR MZN NAD NGN NIO NOK NPR NZD OMR PAB
PEN PGK PHP PKR PLN PYG QAR RON RSD RUB RWF SAR SBD SCR SDG SEK SGD SHP SLE SOS SRD SSP STN SVC SYP SZL
THB TJS TMT TND TOP TRY TTD TWD TZS UAH UGX USD UYU UZS VES VND VUV WST XAF XCD XOF XPF YER ZAR ZMW ZWL
"""
ISO_4217 = frozenset(_ISO_4217_TEXT.split())
# Exchange subunit codes ("GBp" is pence): upper-casing one would turn pence into pounds.
_SUBUNIT_CODES = frozenset({"GBp", "GBX", "ZAC", "ILA", "KWF"})


def normalize_iso_currency(code: str) -> str:
    """Upper-cased ISO 4217 code; ValueError for anything else (subunit codes included)."""
    cleaned = code.strip() if isinstance(code, str) else ""
    if cleaned in _SUBUNIT_CODES:
        raise ValueError(f"{cleaned} is a subunit code, use the major currency")
    upper = cleaned.upper()
    if upper not in ISO_4217:
        raise ValueError(f"Not a valid ISO 4217 currency code: {cleaned[:12]!r}")
    return upper


def default_currency() -> str:
    """The configured default currency code (`DEFAULT_CURRENCY`)."""
    return settings.DEFAULT_CURRENCY


def quantum(currency: str) -> Decimal:
    """Smallest unit of a currency: 0.01 by default, 1 for JPY, 0.001 for KWD."""
    code = currency.upper()
    if code in _ZERO_DECIMAL:
        return Decimal(1)
    if code in _THREE_DECIMAL:
        return Decimal("0.001")
    return Decimal("0.01")


def _as_decimal(value: Decimal | int | str) -> Decimal:
    if isinstance(value, bool | float):
        raise TypeError("money must be Decimal, int or str, not float")
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(value.strip() if isinstance(value, str) else value)
    except InvalidOperation as exc:
        raise ValueError(f"not a decimal number: {value!r}") from exc


def to_money(value: Decimal | int | str, currency: str | None = None) -> Decimal:
    """Round to the currency's minor unit. Rejects float."""
    amount = _as_decimal(value)
    if not amount.is_finite():
        raise ValueError("money must be finite")
    return amount.quantize(quantum(currency or default_currency()), rounding=ROUND_HALF_UP)


def to_decimal(value: Decimal | int | float | str | None, default: Decimal = ZERO) -> Decimal:
    """Boundary conversion for external data (quotes, JSON floats): goes through `str`
    so 0.1 stays 0.1. Not rounded. `None` and non-finite values give `default`."""
    if value is None:
        return default
    try:
        number = Decimal(str(value).strip()) if not isinstance(value, Decimal) else value
    except InvalidOperation:
        return default
    return number if number.is_finite() else default


def quantize_to(value: Decimal, exponent: str | Decimal) -> Decimal:
    """Round half up to a column scale such as `"0.01"` or `"0.00000001"`."""
    return value.quantize(Decimal(exponent), rounding=ROUND_HALF_UP)


_PAREN = re.compile(r"^\((.*)\)$")
_CCY_PREFIX = re.compile(r"^[A-Za-z]{3}\s*")
_CCY_SUFFIX = re.compile(r"\s*[A-Za-z]{3}$")


def parse_amount(text: str, *, decimal_sep: str = ".", group_seps: str = "' ’") -> Decimal:
    """Parse a human-written amount: `1'234.50`, `1 234,50`, `-12.00`, `(12.00)`, `CHF 3'500.00`.

    Parentheses and a trailing minus mean negative. Raises ValueError when unparseable.
    """
    raw = text.strip().replace(" ", " ").replace(" ", " ")
    raw = _CCY_PREFIX.sub("", raw)
    raw = _CCY_SUFFIX.sub("", raw).strip()
    negative = False
    paren = _PAREN.match(raw)
    if paren:
        negative = True
        raw = paren.group(1).strip()
    if raw.endswith("-"):
        negative = not negative
        raw = raw[:-1].strip()
    seps = group_seps + "." if decimal_sep == "," else group_seps
    for sep in seps:
        raw = raw.replace(sep, "")
    if decimal_sep != ".":
        raw = raw.replace(decimal_sep, ".")
    if raw.startswith("+"):
        raw = raw[1:]
    try:
        value = Decimal(raw)
    except InvalidOperation as exc:
        raise ValueError(f"not an amount: {text!r}") from exc
    if not value.is_finite():
        raise ValueError(f"not an amount: {text!r}")
    return -value if negative else value


def money_sum(values: Iterable[Decimal]) -> Decimal:
    """Exact sum (an empty sequence is 0)."""
    total = ZERO
    for value in values:
        total += value
    return total


def convert(amount: Decimal, rate: Decimal, to_currency: str) -> Decimal:
    """`amount * rate` rounded to the target currency's minor unit."""
    return (amount * rate).quantize(quantum(to_currency), rounding=ROUND_HALF_UP)


def _coerce_number_or_string(value: Any) -> Any:
    """Accept JSON numbers and strings; floats go through `str` so 0.1 stays 0.1."""
    if isinstance(value, bool):
        raise ValueError("a boolean is not an amount")
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, str):
        return value.strip()
    return value


def _fit(scale: str, max_abs: Decimal) -> Any:
    """Validator that checks a number is finite and in range, then rounds it to a column scale."""

    def check(value: Decimal) -> Decimal:
        if not value.is_finite() or abs(value) >= max_abs:
            raise ValueError("number out of range")
        return quantize_to(value, scale)

    return AfterValidator(check)


# Inputs are rounded to the column scale on the way in, so an object never holds a value
# the database would round differently (sessions use expire_on_commit=False).
MoneyIn = Annotated[Decimal, BeforeValidator(_coerce_number_or_string), _fit("0.01", Decimal(10) ** 12)]
PriceIn = Annotated[Decimal, BeforeValidator(_coerce_number_or_string), _fit("0.000001", Decimal(10) ** 12)]
QtyIn = Annotated[Decimal, BeforeValidator(_coerce_number_or_string), _fit("0.00000001", Decimal(10) ** 12)]
MoneyOut = Annotated[Decimal, PlainSerializer(float, return_type=float, when_used="json")]
