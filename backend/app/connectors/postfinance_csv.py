"""PostFinance CSV export (semicolon separated, metadata rows before the column header).

Rows 1-6 hold metadata (Datum von, Datum bis, Kategorie, Konto, Waehrung), then the header
`Datum;Bewegungstyp;Avisierungstext;Gutschrift in CHF;Lastschrift in CHF;Label;Kategorie`.
The export has no reference column; identity comes from the content hash (plan B.2).
"""

from __future__ import annotations

import re
from datetime import date
from typing import ClassVar

from app.connectors._common import (
    SkipLog,
    check_size,
    csv_rows,
    decode_text,
    head_text,
    parse_day,
    parse_decimal,
    single_statement,
    statement_currency,
    valid_iban,
)
from app.connectors.base import (
    BANK_POLICY,
    AccountHint,
    AccountKind,
    MatchPolicy,
    ParsedStatement,
    ParseError,
    ParseOptions,
    StatementLine,
)
from app.core.money import ZERO

_DATE_FORMAT = ("%d.%m.%Y",)
_KAUF = re.compile(r"KARTEN NR\.\s*\S+\s+(.+?)(?:\s+\(CH\)|\s+WAREN\s)")
_PFPAY = re.compile(r"PF PAY KAUF/\S+\s+VOM\s+\S+\s+(.+?)(?:\s+N/A|\s+PAYMENT)")
_TWINT = re.compile(r"(?:VON|AN)\s+TELEFON-NR\.\s*\S+\s+(.+?)(?:\s+MITTEILUNGEN:|\s*$)")
_CCY_IN_COLUMN = re.compile(r"\b([A-Z]{3})\b")


class PostfinanceCsv:
    code: ClassVar[str] = "postfinance_csv"
    label: ClassVar[str] = "PostFinance CSV export"
    account_kind: ClassVar[AccountKind] = AccountKind.BANK
    institution: ClassVar[str | None] = "PostFinance"
    MATCH_POLICY: ClassVar[MatchPolicy] = BANK_POLICY

    def sniff(self, filename: str, head: bytes) -> float:
        text = head_text(head)
        if "Avisierungstext" in text and ("Gutschrift" in text or "Lastschrift" in text):
            return 1.0
        return 0.0

    def parse(self, data: bytes, options: ParseOptions) -> list[ParsedStatement]:
        check_size(data, options)
        lines = decode_text(data).strip().split("\n")
        header_idx = next((i for i, line in enumerate(lines) if "Avisierungstext" in line), None)
        if header_idx is None:
            raise ParseError("Not a PostFinance CSV: the header row with Avisierungstext was not found")
        meta = _metadata(lines[:header_idx])
        rows = csv_rows(lines[header_idx:], ";", options)
        header = [h.strip().strip('"') for h in next(rows)]
        cols = _columns(header)
        currency = (cols.currency or meta.get("währung") or statement_currency(options)).upper()

        skipped = SkipLog()
        out: list[StatementLine] = []
        for row_no, row in enumerate(rows, start=1):
            line = _line(row, row_no, cols, currency, skipped)
            if line is not None:
                out.append(line)

        iban = valid_iban(meta.get("konto"))
        account = AccountHint(
            kind=AccountKind.BANK, institution=self.institution, currency=currency, iban=iban
        )
        period = (_meta_date(meta, "datum von"), _meta_date(meta, "datum bis"))
        return [single_statement(account, out, skipped.warnings(), period=period)]


class _Columns:
    def __init__(self, date: int, text: int, credit: int, debit: int, currency: str | None) -> None:
        self.date, self.text, self.credit, self.debit, self.currency = date, text, credit, debit, currency


def _columns(header: list[str]) -> _Columns:
    def find(prefix: str) -> int | None:
        return next((i for i, h in enumerate(header) if h.startswith(prefix)), None)

    date_i, text_i, credit_i, debit_i = (
        find("Datum"),
        find("Avisierungstext"),
        find("Gutschrift"),
        find("Lastschrift"),
    )
    if date_i is None or text_i is None or credit_i is None or debit_i is None:
        raise ParseError(
            "Not a PostFinance CSV: Datum, Avisierungstext, Gutschrift or Lastschrift column missing"
        )
    ccy_match = _CCY_IN_COLUMN.search(header[credit_i].replace("Gutschrift", ""))
    return _Columns(date_i, text_i, credit_i, debit_i, ccy_match.group(1) if ccy_match else None)


def _metadata(lines: list[str]) -> dict[str, str]:
    meta: dict[str, str] = {}
    for line in lines:
        key, sep, value = line.partition(":")
        if sep:
            meta[key.strip().lower()] = value.strip().strip(";")
    return meta


def _meta_date(meta: dict[str, str], key: str) -> date | None:
    try:
        return parse_day(meta[key], _DATE_FORMAT) if key in meta else None
    except ValueError:
        return None


def _cell(row: list[str], index: int) -> str:
    return row[index].strip() if index < len(row) else ""


def _line(
    row: list[str], row_no: int, cols: _Columns, currency: str, skipped: SkipLog
) -> StatementLine | None:
    date_str = _cell(row, cols.date)
    credit_str, debit_str = _cell(row, cols.credit), _cell(row, cols.debit)
    if not date_str or (not credit_str and not debit_str):
        return None
    try:
        day = parse_day(date_str, _DATE_FORMAT)
        amount = ZERO
        if credit_str:
            amount = parse_decimal(credit_str)
        elif debit_str:
            amount = parse_decimal(debit_str)
            if amount > 0:
                amount = -amount  # a debit is money out
    except ValueError:
        skipped.skip(row_no, "unreadable date or amount")
        return None
    description = _cell(row, cols.text).strip('"')
    return StatementLine(
        external_ref=None,
        date=day,
        booking_date=day,
        value_date=None,
        amount=amount,
        currency=currency,
        description=description,
        merchant_raw=extract_merchant(description) or None,
    )


def extract_merchant(description: str) -> str:
    """Merchant out of the typical PostFinance booking texts; the whole text when no pattern fits."""
    for pattern in (_KAUF, _PFPAY):
        found = pattern.search(description)
        if found:
            return found.group(1).strip()
    if "TWINT" in description:
        found = _TWINT.search(description)
        return found.group(1).strip() if found else "TWINT"
    return description
