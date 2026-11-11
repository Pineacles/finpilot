from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.connectors.base import ParseError
from app.connectors.valiant_csv import ValiantCsv

CONNECTOR = ValiantCsv()


def test_parse_two_and_four_digit_years(fixture_bytes, options):
    (stmt,) = CONNECTOR.parse(fixture_bytes("valiant/export.csv"), options)
    assert len(stmt.lines) == 4  # the Saldo footer row has no date and is ignored
    first, second = stmt.lines[:2]
    assert (first.date, first.amount, first.value_date) == (
        date(2026, 3, 15),
        Decimal("-25.90"),
        date(2026, 3, 16),
    )
    assert (second.date, second.amount) == (date(2026, 3, 16), Decimal("3250.75"))
    assert first.external_ref is None
    assert first.currency == "CHF"


def test_identical_lines_are_kept(fixture_bytes, options):
    (stmt,) = CONNECTOR.parse(fixture_bytes("valiant/export.csv"), options)
    assert stmt.lines[2] == stmt.lines[3]


def test_missing_header_raises(options):
    with pytest.raises(ParseError):
        CONNECTOR.parse(b"Foo;Bar\n1;2\n", options)


def test_bad_row_skipped_with_warning(options):
    data = b"Datum;Buchungstext;Betrag;Saldo;Valuta\n31.02.26;Broken;-1.00;;\n01.03.26;Fine;-2.00;;\n"
    (stmt,) = CONNECTOR.parse(data, options)
    assert [line.description for line in stmt.lines] == ["Fine"]
    assert len(stmt.warnings) == 1


def test_sniff(fixture_bytes):
    assert CONNECTOR.sniff("x.csv", fixture_bytes("valiant/export.csv")) == 1.0
    assert CONNECTOR.sniff("x.csv", fixture_bytes("postfinance/export.csv")) == 0.0
