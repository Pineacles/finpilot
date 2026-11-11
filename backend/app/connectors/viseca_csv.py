"""Viseca One CSV/TSV export (my.viseca.ch), card statements.

Sign convention: Viseca shows purchases as positive and bill payments as negative. Here a purchase
is negative (money out of the card account) and a payment positive. Rows not yet BOOKED/BILLED
are skipped. Unknown headers raise `ParseError`.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import ClassVar

from app.connectors._common import (
    SkipLog,
    card_last4,
    check_size,
    csv_rows,
    decode_text,
    head_text,
    parse_day,
    parse_decimal,
    single_statement,
    statement_currency,
)
from app.connectors.base import (
    CARD_POLICY,
    AccountHint,
    AccountKind,
    MatchPolicy,
    ParsedStatement,
    ParseError,
    ParseOptions,
    StatementLine,
    TxnKind,
)

REQUIRED_COLUMNS = ("TransactionId", "Date", "Amount")
_BOOKED_STATES = ("BOOKED", "BILLED")
_DATE_FORMATS = ("%d/%m/%Y", "%Y-%m-%d")
# Only columns that hold a masked number or exactly four digits count; an opaque CardId does not.
_CARD_COLUMNS = ("CardNumber", "CardLast4", "CardNo", "MaskedCardNumber")
_SETTLEMENT_MERCHANT = "Viseca Bill Payment"
_FEE_MERCHANT = "Viseca fee"
_INTEREST_MERCHANT = "Viseca interest"


class VisecaCsv:
    code: ClassVar[str] = "viseca_csv"
    label: ClassVar[str] = "Viseca card export (CSV)"
    account_kind: ClassVar[AccountKind] = AccountKind.CARD
    institution: ClassVar[str | None] = "Viseca"
    MATCH_POLICY: ClassVar[MatchPolicy] = CARD_POLICY
    # Lower-case words that mark the bank debit paying this issuer's bill (plan B.6.1).
    DEFAULT_SETTLEMENT_PATTERNS: ClassVar[tuple[str, ...]] = ("viseca",)

    def sniff(self, filename: str, head: bytes) -> float:
        text = head_text(head)
        if "TransactionId" in text and "MerchantName" in text:
            return 1.0
        return 0.0

    def parse(self, data: bytes, options: ParseOptions) -> list[ParsedStatement]:
        check_size(data, options)
        lines = [line for line in decode_text(data).strip().split("\n") if line.strip()]
        if not lines:
            raise ParseError("The file is empty")
        delimiter, lines = _delimiter(lines)
        rows = csv_rows(lines, delimiter, options)
        header = [h.strip() for h in next(rows, [])]
        missing = [c for c in REQUIRED_COLUMNS if c not in header]
        if missing:
            raise ParseError("Not a Viseca export: missing column(s) " + ", ".join(missing))
        index = {name: i for i, name in enumerate(header)}

        skipped = SkipLog()
        out: list[StatementLine] = []
        for row_no, row in enumerate(rows, start=1):
            line = _line(_Row(row, index), row_no, skipped, statement_currency(options))
            if line is not None:
                out.append(line)

        currencies = {line.currency for line in out}
        last4s = {line.card_last4 for line in out if line.card_last4}
        account = AccountHint(
            kind=AccountKind.CARD,
            institution=self.institution,
            currency=next(iter(currencies)) if len(currencies) == 1 else None,
            card_last4=next(iter(last4s)) if len(last4s) == 1 else None,
        )
        return [single_statement(account, out, skipped.warnings())]


def _delimiter(lines: list[str]) -> tuple[str, list[str]]:
    header = lines[0]
    if "\t" in header:
        return "\t", lines
    if ";" in header:
        return ";", lines
    if header.count(",") >= 5:
        return ",", lines
    # Last resort: runs of spaces separate the columns (a copy-paste from the web page).
    return "\t", [re.sub(r"  +", "\t", line) for line in lines]


class _Row:
    def __init__(self, cells: list[str], index: dict[str, int]) -> None:
        self._cells = cells
        self._index = index

    def get(self, name: str) -> str:
        i = self._index.get(name)
        return self._cells[i].strip() if i is not None and i < len(self._cells) else ""


def _line(row: _Row, row_no: int, skipped: SkipLog, default_ccy: str) -> StatementLine | None:
    state = row.get("StateType")
    if state and state not in _BOOKED_STATES:
        skipped.skip(row_no, "not booked yet")
        return None
    date_str, amount_str = row.get("Date"), row.get("Amount")
    if not date_str or not amount_str:
        return None
    try:
        day = parse_day(date_str.split(" ")[0], _DATE_FORMATS)
        raw_amount = parse_decimal(amount_str)
    except ValueError:
        skipped.skip(row_no, "unreadable date or amount")
        return None
    # Viseca: positive = purchase (out), negative = payment towards the bill (in).
    amount = abs(raw_amount) if raw_amount < 0 else -abs(raw_amount)

    currency = (row.get("Currency") or default_ccy).upper()
    original_amount, original_currency = _original(row, currency, amount)

    merchant, place, details = row.get("MerchantName"), row.get("MerchantPlace"), row.get("Details")
    description = details or merchant
    if place:
        description = f"{description} - {place}"
    merchant_raw: str | None = merchant or details or None
    kind: TxnKind | None = None
    lowered = details.lower()
    if "ihre zahlung" in lowered:
        merchant_raw, kind = _SETTLEMENT_MERCHANT, TxnKind.SETTLEMENT
    elif "verzugszins" in lowered:
        merchant_raw, kind = _INTEREST_MERCHANT, TxnKind.REGULAR
    elif "bearbeitungsgebühr" in lowered or "rechnungsgebühr" in lowered:
        merchant_raw, kind = _FEE_MERCHANT, TxnKind.REGULAR

    last4 = next((v for name in _CARD_COLUMNS if (v := card_last4(row.get(name)))), None)
    return StatementLine(
        external_ref=row.get("TransactionId") or None,
        date=day,
        booking_date=None,
        value_date=None,
        amount=amount,
        currency=currency,
        original_amount=original_amount,
        original_currency=original_currency,
        description=description,
        merchant_raw=merchant_raw,
        card_last4=last4,
        hint_kind=kind,
        state=state or None,
    )


def _original(row: _Row, currency: str, amount: Decimal) -> tuple[Decimal | None, str | None]:
    """Foreign-currency amount, signed like the booking amount; None when the currency is the same."""
    text, ccy = row.get("OriginalAmount"), row.get("OriginalCurrency").upper()
    if not text or not ccy or ccy == currency:
        return None, None
    try:
        value = parse_decimal(text)
    except ValueError:
        return None, None
    return (-abs(value) if amount < 0 else abs(value)), ccy
