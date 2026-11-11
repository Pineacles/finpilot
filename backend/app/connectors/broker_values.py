"""Cell value parsing for broker exports: text, decimals, dates, ids (pure)."""

from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal
from typing import Any

from app.core.money import parse_amount

_ISIN = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}\d$")
_TZ_SUFFIX = re.compile(r"(Z|[+-]\d{2}:?\d{2})$")


def cell_text(value: Any) -> str:
    """A cell as trimmed text; whole floats lose the ".0" Excel adds to ids."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, Decimal) and value == value.to_integral_value():
        return str(int(value))
    if isinstance(value, dt.datetime | dt.date):
        return value.isoformat()
    return " ".join(str(value).split())


def cell_decimal(value: Any, decimal_sep: str = ".") -> Decimal | None:
    """None for an empty cell; ValueError for text that is not a number."""
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, bool):
        raise ValueError("not a number")
    if isinstance(value, int | float | Decimal):
        number = Decimal(str(value))
        if not number.is_finite():
            raise ValueError("not a number")
        return number
    group = "' ’," if decimal_sep == "." else "' ’."
    return parse_amount(str(value), decimal_sep=decimal_sep, group_seps=group.replace(decimal_sep, ""))


def cell_date(value: Any, formats: tuple[str, ...]) -> dt.datetime:
    """An aware UTC datetime; ValueError when no format fits."""
    if isinstance(value, dt.datetime):
        return value.replace(tzinfo=dt.UTC) if value.tzinfo is None else value.astimezone(dt.UTC)
    if isinstance(value, dt.date):
        return dt.datetime(value.year, value.month, value.day, tzinfo=dt.UTC)
    text = cell_text(value)
    for fmt in formats:
        try:
            return dt.datetime.strptime(text, fmt).replace(tzinfo=dt.UTC)
        except ValueError:
            continue
    if _TZ_SUFFIX.search(text):
        try:
            return dt.datetime.fromisoformat(text).astimezone(dt.UTC)
        except ValueError:
            pass
    raise ValueError("unreadable date")


def valid_isin(text: str) -> str | None:
    candidate = text.replace(" ", "").upper()
    return candidate if _ISIN.match(candidate) else None
