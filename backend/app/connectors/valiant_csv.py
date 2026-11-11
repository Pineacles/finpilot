"""Legacy Valiant CSV export (`Datum;Buchungstext;Betrag;Saldo;Valuta`), optional.

The export has no references and no recipient detail for batched payments; TWINT rows carry
the merchant or person name in the text. Identity comes from the content hash (plan B.2).
"""

from __future__ import annotations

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

_HEADER_PREFIX = "Datum;Buchungstext;Betrag"
_DATE_FORMATS = ("%d.%m.%Y", "%d.%m.%y")


class ValiantCsv:
    code: ClassVar[str] = "valiant_csv"
    label: ClassVar[str] = "Valiant CSV export"
    account_kind: ClassVar[AccountKind] = AccountKind.BANK
    institution: ClassVar[str | None] = "Valiant"
    MATCH_POLICY: ClassVar[MatchPolicy] = BANK_POLICY

    def sniff(self, filename: str, head: bytes) -> float:
        text = head_text(head)
        if _HEADER_PREFIX in text:
            return 1.0
        if "Buchungstext" in text and "Betrag" in text and "Avisierungstext" not in text:
            return 0.7
        return 0.0

    def parse(self, data: bytes, options: ParseOptions) -> list[ParsedStatement]:
        check_size(data, options)
        lines = decode_text(data).strip().split("\n")
        header_idx = next(
            (i for i, line in enumerate(lines) if line.strip().startswith(_HEADER_PREFIX)), None
        )
        if header_idx is None:
            raise ParseError("Not a Valiant CSV: the header row Datum;Buchungstext;Betrag was not found")
        columns = [c.strip() for c in lines[header_idx].strip().split(";")]
        value_col = columns.index("Valuta") if "Valuta" in columns else None
        currency = statement_currency(options)

        skipped = SkipLog()
        out: list[StatementLine] = []
        for row_no, row in enumerate(csv_rows(lines[header_idx + 1 :], ";", options), start=1):
            if len(row) < 3 or not row[0].strip():
                continue
            date_str, description, amount_str = (row[i].strip() for i in range(3))
            if not date_str or not description or not amount_str:
                continue
            try:
                booked = parse_day(date_str, _DATE_FORMATS)
                amount = parse_decimal(amount_str)
            except ValueError:
                skipped.skip(row_no, "unreadable date or amount")
                continue
            value_date = None
            if value_col is not None and len(row) > value_col and row[value_col].strip():
                try:
                    value_date = parse_day(row[value_col].strip(), _DATE_FORMATS)
                except ValueError:
                    value_date = None
            out.append(
                StatementLine(
                    external_ref=None,
                    date=booked,
                    booking_date=booked,
                    value_date=value_date,
                    amount=amount,
                    currency=currency,
                    description=description,
                    merchant_raw=None,
                )
            )
        account = AccountHint(kind=AccountKind.BANK, institution=self.institution, currency=currency)
        return [single_statement(account, out, skipped.warnings())]
