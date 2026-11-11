"""Helpers shared by the statement connectors (pure)."""

from __future__ import annotations

import csv
import re
from collections.abc import Iterable, Iterator
from datetime import date
from decimal import Decimal

from app.connectors.base import AccountHint, ParsedStatement, ParseError, ParseOptions, StatementLine
from app.core.clock import parse_date
from app.core.money import default_currency, parse_amount

_TEXT_ENCODINGS = ("utf-8-sig", "cp1252", "iso-8859-1")
_MAX_LISTED_SKIPS = 5
_LAST4 = re.compile(r"(?:[*•]+|[xX]{2,})[\s-]*(\d{4})(?!\d)|^\s*(\d{4})\s*$")
_IBAN = re.compile(r"^[A-Z]{2}\d{2}[A-Z0-9]{11,30}$")


def check_size(data: bytes, options: ParseOptions) -> None:
    if len(data) > options.max_bytes:
        raise ParseError(f"File is too large (limit {options.max_bytes // (1024 * 1024)} MB)")


def decode_text(data: bytes) -> str:
    for encoding in _TEXT_ENCODINGS:
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ParseError("Could not decode the file as text")


def excerpt(text: str, limit: int = 40) -> str:
    """A short, single-line excerpt for error messages."""
    flat = " ".join(text.split())
    return flat[:limit] + ("..." if len(flat) > limit else "")


def statement_currency(options: ParseOptions) -> str:
    return (options.currency or default_currency()).upper()


def parse_decimal(text: str) -> Decimal:
    """Bank-export amount (`1'234.50`, `12,5`); raises ValueError when unreadable."""
    return parse_amount(text.replace(",", "."))


def parse_day(text: str, formats: Iterable[str]) -> date:
    """First format that fits; raises ValueError when none does."""
    for fmt in formats:
        try:
            return parse_date(text, fmt)
        except ValueError:
            continue
    raise ValueError("unreadable date")


def card_last4(text: str | None) -> str | None:
    """Last four digits of a masked card number (`535445******3303`), else None."""
    if not text:
        return None
    match = _LAST4.search(text.strip())
    return (match.group(1) or match.group(2)) if match else None


def valid_iban(text: str | None) -> str | None:
    if not text:
        return None
    candidate = text.replace(" ", "").upper()
    return candidate if _IBAN.match(candidate) else None


class SkipLog:
    """Collects skipped rows as safe warnings (row numbers and reasons, never content)."""

    def __init__(self) -> None:
        self._by_reason: dict[str, list[int]] = {}

    def skip(self, line_no: int, reason: str) -> None:
        self._by_reason.setdefault(reason, []).append(line_no)

    def count(self, reason: str) -> int:
        return len(self._by_reason.get(reason, []))

    def warnings(self) -> list[str]:
        out: list[str] = []
        for reason, rows in self._by_reason.items():
            shown = ", ".join(str(n) for n in rows[:_MAX_LISTED_SKIPS])
            more = f" and {len(rows) - _MAX_LISTED_SKIPS} more" if len(rows) > _MAX_LISTED_SKIPS else ""
            out.append(f"{len(rows)} row(s) skipped: {reason} (rows {shown}{more})")
        return out


def csv_rows(lines: Iterable[str], delimiter: str, options: ParseOptions) -> Iterator[list[str]]:
    """`csv.reader` with the row cap and a ParseError for oversize fields."""
    reader = csv.reader(lines, delimiter=delimiter)
    count = 0
    try:
        for row in reader:
            count += 1
            if count > options.max_rows:
                raise ParseError(f"Too many rows (limit {options.max_rows})")
            yield row
    except csv.Error as exc:
        raise ParseError("The file is not valid CSV", reader.line_num) from exc


def single_statement(
    account: AccountHint,
    lines: list[StatementLine],
    warnings: list[str],
    *,
    period: tuple[date | None, date | None] = (None, None),
    opening_balance: Decimal | None = None,
    closing_balance: Decimal | None = None,
) -> ParsedStatement:
    """Wrap the lines of a file without statement structure; the period defaults to the line dates."""
    dates = [line.date for line in lines]
    return ParsedStatement(
        account=account,
        statement_id=None,
        sequence_no=None,
        period_start=period[0] or (min(dates) if dates else None),
        period_end=period[1] or (max(dates) if dates else None),
        opening_balance=opening_balance,
        closing_balance=closing_balance,
        lines=lines,
        warnings=warnings,
    )


def head_text(head: bytes) -> str:
    """The head of a file as text for sniffing; empty for binary content such as PDF."""
    if head.startswith(b"%PDF") or b"\x00" in head:
        return ""
    return head.decode("utf-8", errors="replace")
