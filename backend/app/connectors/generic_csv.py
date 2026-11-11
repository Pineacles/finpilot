"""Column-mapped CSV for any export without a dedicated connector.

The user maps columns once (date, amount or debit/credit, description); the mapping travels in
`ParseOptions.mapping`. This connector is never picked by sniffing: the caller selects it.
"""

from __future__ import annotations

import functools
import io
from decimal import Decimal
from typing import ClassVar

from app.connectors._common import (
    SkipLog,
    check_size,
    csv_rows,
    decode_text,
    parse_day,
    single_statement,
    statement_currency,
)
from app.connectors.base import (
    BANK_POLICY,
    AccountHint,
    AccountKind,
    ColumnMapping,
    MatchPolicy,
    ParsedStatement,
    ParseError,
    ParseOptions,
    StatementLine,
)
from app.core.money import parse_amount

PREVIEW_ROWS = 10
_DELIMITERS = (";", ",", "\t", "|")


def sniff_delimiter(sample: str) -> str:
    """The delimiter that splits the header into most columns; comma when none does."""
    header = sample.split("\n", 1)[0]
    counts = {d: header.count(d) for d in _DELIMITERS}
    best = max(counts, key=lambda d: counts[d])
    return best if counts[best] > 0 else ","


def preview(data: bytes, options: ParseOptions, max_rows: int = PREVIEW_ROWS) -> dict[str, object]:
    """Header and the first rows, for the column-mapping screen."""
    check_size(data, options)
    text = decode_text(data).strip()
    if not text:
        return {"columns": [], "rows": [], "delimiter": ","}
    delimiter = sniff_delimiter(text)
    rows = csv_rows(io.StringIO(text), delimiter, options)
    columns = [c.strip() for c in next(rows, [])]
    sample: list[dict[str, str]] = []
    for row in rows:
        sample.append({name: (row[i] if i < len(row) else "") for i, name in enumerate(columns)})
        if len(sample) >= max_rows:
            break
    return {"columns": columns, "rows": sample, "delimiter": delimiter}


class GenericCsv:
    code: ClassVar[str] = "generic_csv"
    label: ClassVar[str] = "CSV with column mapping"
    account_kind: ClassVar[AccountKind] = AccountKind.BANK
    institution: ClassVar[str | None] = None
    MATCH_POLICY: ClassVar[MatchPolicy] = BANK_POLICY

    def sniff(self, filename: str, head: bytes) -> float:
        return 0.0  # selected explicitly, together with a mapping

    def parse(self, data: bytes, options: ParseOptions) -> list[ParsedStatement]:
        mapping = options.mapping
        if mapping is None:
            raise ParseError("A column mapping is required for this import")
        check_size(data, options)
        text = decode_text(data).strip()
        if not text:
            raise ParseError("The file is empty")
        rows = csv_rows(io.StringIO(text), sniff_delimiter(text), options)
        header = [c.strip() for c in next(rows)]
        needed = [
            c for c in (mapping.date_col, mapping.amount_col, mapping.debit_col, mapping.credit_col) if c
        ]
        absent = [c for c in needed if c not in header]
        if absent:
            raise ParseError("Mapped column(s) not found in the file: " + ", ".join(a[:40] for a in absent))
        index = {name: i for i, name in enumerate(header)}
        currency = (mapping.currency or statement_currency(options)).upper()

        skipped = SkipLog()
        out: list[StatementLine] = []
        for row_no, row in enumerate(rows, start=1):
            line = _line(row, row_no, index, mapping, currency, skipped)
            if line is not None:
                out.append(line)
        account = AccountHint(kind=AccountKind.BANK, institution=None, currency=currency)
        return [single_statement(account, out, skipped.warnings())]


def _cell(row: list[str], index: dict[str, int], column: str | None) -> str:
    i = index.get(column) if column else None
    return row[i].strip() if i is not None and i < len(row) else ""


def _parse(text: str, mapping: ColumnMapping) -> Decimal:
    group = "' ’," if mapping.decimal_separator == "." else "' ’"
    return parse_amount(text, decimal_sep=mapping.decimal_separator, group_seps=group)


def _amount(row: list[str], index: dict[str, int], mapping: ColumnMapping) -> Decimal | None:
    """Signed amount, or None for a row without one; ValueError when unreadable."""
    parse = functools.partial(_parse, mapping=mapping)
    if mapping.debit_col or mapping.credit_col:
        credit = _cell(row, index, mapping.credit_col)
        debit = _cell(row, index, mapping.debit_col)
        if credit:
            return abs(parse(credit))
        return -abs(parse(debit)) if debit else None
    raw = _cell(row, index, mapping.amount_col)
    return parse(raw) if raw else None


def _line(
    row: list[str],
    row_no: int,
    index: dict[str, int],
    mapping: ColumnMapping,
    currency: str,
    skipped: SkipLog,
) -> StatementLine | None:
    date_str = _cell(row, index, mapping.date_col)
    if not date_str:
        return None
    try:
        day = parse_day(date_str, (mapping.date_format,))
        amount = _amount(row, index, mapping)
    except ValueError:
        skipped.skip(row_no, "unreadable date or amount")
        return None
    if amount is None:
        return None
    if mapping.invert_amount:
        amount = -amount
    description = _cell(row, index, mapping.description_col)
    return StatementLine(
        external_ref=None,
        date=day,
        booking_date=day,
        value_date=None,
        amount=amount,
        currency=currency,
        description=description,
        merchant_raw=description or None,
    )
