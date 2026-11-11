from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.connectors.base import ColumnMapping, ParseError, ParseOptions
from app.connectors.generic_csv import GenericCsv, preview

CONNECTOR = GenericCsv()
MAPPING = ColumnMapping(
    date_col="Date", debit_col="Debit", credit_col="Credit", description_col="Reference text", currency="EUR"
)


def _parse(data: bytes, mapping: ColumnMapping | None):
    return CONNECTOR.parse(data, ParseOptions(mapping=mapping))


def test_mapping_roundtrip(fixture_bytes):
    data = fixture_bytes("generic/export.csv")
    (stmt,) = _parse(data, MAPPING)
    again = ColumnMapping.model_validate(MAPPING.model_dump())
    assert again == MAPPING
    assert _parse(data, again) == [stmt]
    assert [(line.date, line.amount, line.currency) for line in stmt.lines] == [
        (date(2026, 4, 3), Decimal("-45.00"), "EUR"),
        (date(2026, 4, 4), Decimal("12.50"), "EUR"),
        (date(2026, 4, 5), Decimal("-1234.50"), "EUR"),
    ]
    assert stmt.lines[0].description == "Example Gym"


def test_single_amount_column_and_invert():
    data = b"Datum;Betrag;Text\n01.05.2026;1'234,50;Rent\n02.05.2026;-5,00;Coffee\n"
    mapping = ColumnMapping(
        date_col="Datum", amount_col="Betrag", description_col="Text", decimal_separator=","
    )
    (stmt,) = _parse(data, mapping)
    assert [line.amount for line in stmt.lines] == [Decimal("1234.50"), Decimal("-5.00")]
    (inverted,) = _parse(data, mapping.model_copy(update={"invert_amount": True}))
    assert [line.amount for line in inverted.lines] == [Decimal("-1234.50"), Decimal("5.00")]


def test_mapping_needs_an_amount_source():
    with pytest.raises(ValueError):
        ColumnMapping(date_col="Date")


def test_mapping_required(fixture_bytes):
    with pytest.raises(ParseError):
        _parse(fixture_bytes("generic/export.csv"), None)


def test_unknown_mapped_column_raises(fixture_bytes):
    with pytest.raises(ParseError):
        _parse(fixture_bytes("generic/export.csv"), MAPPING.model_copy(update={"date_col": "Nope"}))


def test_bad_rows_skipped_with_warning():
    data = b"Date,Amount\n01.01.2026,5.00\nbad,1.00\n02.01.2026,x\n,\n"
    (stmt,) = _parse(data, ColumnMapping(date_col="Date", amount_col="Amount"))
    assert len(stmt.lines) == 1
    assert len(stmt.warnings) == 1


def test_preview(fixture_bytes, options):
    result = preview(fixture_bytes("generic/export.csv"), options, max_rows=2)
    assert result["columns"] == ["Date", "Reference text", "Debit", "Credit"]
    assert result["delimiter"] == ","
    assert len(result["rows"]) == 2  # type: ignore[arg-type]


def test_never_sniffed(fixture_bytes):
    assert CONNECTOR.sniff("export.csv", fixture_bytes("generic/export.csv")) == 0.0
