"""Shared helpers for live notification parsers (pure: no database, no clock, no network)."""

from __future__ import annotations

import re
from decimal import Decimal

from app.core.money import parse_amount

# A number as written in notifications: 1'234.50, 1 234,50, 1.234,50, 12.5, 7.
NUMBER = r"\d(?:[\d'’  .,]*\d)?"
_SPACES = re.compile(r"[ \t  ]+")


def collapse(text: str) -> str:
    """Collapse runs of blanks inside each line and trim the lines; line breaks are kept."""
    return "\n".join(_SPACES.sub(" ", line).strip() for line in text.replace("\r", "").split("\n")).strip()


def _decimal_mark(raw: str) -> str:
    """Which of `.` and `,` is the decimal mark of `raw` (`.` when there is none)."""
    last_dot, last_comma = raw.rfind("."), raw.rfind(",")
    if last_dot >= 0 and last_comma >= 0:
        return "." if last_dot > last_comma else ","
    for mark in (",", "."):
        if mark in raw:
            tail = raw.rsplit(mark, 1)[1]
            # repeated, or exactly three digits after it: a thousands mark (money has two decimals)
            return mark if raw.count(mark) == 1 and len(tail) != 3 else ""
    return "."


def parse_number(text: str) -> Decimal:
    """Parse a written amount in Swiss, German or English format with `app.core.money.parse_amount`.

    Blanks and apostrophes are group marks. When both `.` and `,` occur the last one is the
    decimal mark. A single separator is the decimal mark unless exactly three digits follow it
    (then it groups thousands, since money has two decimals). Raises ValueError when unparseable.
    """
    raw = text.strip().replace("\u00a0", " ")
    mark = _decimal_mark(raw)
    if mark == "":
        raw = raw.replace(".", "").replace(",", "")
        mark = "."
    other = "," if mark == "." else "."
    return parse_amount(raw, decimal_sep=mark, group_seps="' ’" + other)
