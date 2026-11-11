from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.connectors.base import AccountKind, ParseError, ParseOptions
from app.connectors.postfinance_csv import PostfinanceCsv
from app.connectors.postfinance_pdf import PostfinancePdf
from tests.connectors.pdf_builder import BANK_LINES, build_pdf


def test_pdf_and_csv_parse(fixture_bytes, options):
    (csv_stmt,) = PostfinanceCsv().parse(fixture_bytes("postfinance/export.csv"), options)
    (pdf_stmt,) = PostfinancePdf().parse(fixture_bytes("postfinance/statement.pdf"), options)

    assert csv_stmt.account.iban == "CH9300762011623852957"
    assert (csv_stmt.period_start, csv_stmt.period_end) == (date(2026, 3, 1), date(2026, 3, 31))
    assert [(line.amount, line.merchant_raw) for line in csv_stmt.lines] == [
        (Decimal("5000.00"), "Example Employer Wage"),
        (Decimal("-89.50"), "Example Grocer Zurich"),
        (Decimal("-20.00"), "Example Friend"),
    ]
    assert all(line.external_ref is None for line in csv_stmt.lines)

    assert pdf_stmt.account.iban == "CH9300762011623852957"
    assert [(line.date, line.amount) for line in pdf_stmt.lines] == [
        (date(2026, 3, 5), Decimal("5000.00")),
        (date(2026, 3, 10), Decimal("-89.50")),
        (date(2026, 3, 10), Decimal("20.00")),  # TWINT line without its own date inherits the last one
    ]
    assert pdf_stmt.lines[1].merchant_raw == "Example Grocer Zurich"
    assert pdf_stmt.lines[1].description.endswith("(CH)")
    assert (pdf_stmt.opening_balance, pdf_stmt.closing_balance) == (Decimal("1000.00"), Decimal("5930.50"))
    assert sum(line.amount for line in pdf_stmt.lines) == pdf_stmt.closing_balance - pdf_stmt.opening_balance


def test_card_bill_pdf(fixture_bytes, options):
    (stmt,) = PostfinancePdf().parse(fixture_bytes("postfinance/card_bill.pdf"), options)
    assert stmt.account.kind is AccountKind.CARD
    assert stmt.closing_balance == Decimal("-1100.05")
    hotel, shop, refund = stmt.lines
    assert (hotel.amount, hotel.date, hotel.booking_date) == (
        Decimal("-50.00"),
        date(2026, 3, 10),
        date(2026, 3, 12),
    )
    assert (hotel.original_amount, hotel.original_currency) == (Decimal("-45.00"), "EUR")
    assert hotel.merchant_raw == "Example Hotel Paris"
    assert shop.amount == Decimal("-20.00")
    assert refund.amount == Decimal("12.50")


def test_pdf_with_one_kontostand_takes_no_balance(options):
    lines = [line for line in BANK_LINES if not line.startswith("31.03.26")]
    (stmt,) = PostfinancePdf().parse(build_pdf(lines), options)
    assert stmt.opening_balance is None and stmt.closing_balance is None
    assert any("Kontostand" in w for w in stmt.warnings)


def test_pdf_page_cap(fixture_bytes):
    with pytest.raises(ParseError):
        PostfinancePdf().parse(fixture_bytes("postfinance/statement.pdf"), ParseOptions(max_pdf_pages=0))


def test_unrelated_and_broken_pdf(options):
    with pytest.raises(ParseError):
        PostfinancePdf().parse(build_pdf(["Just some letter", "with no table"]), options)
    with pytest.raises(ParseError):
        PostfinancePdf().parse(b"%PDF-1.4 not really", options)


def test_csv_without_header_raises(options):
    with pytest.raises(ParseError):
        PostfinanceCsv().parse(b"Datum;Betrag\n01.01.2026;1.00\n", options)


def test_csv_currency_from_column_name(options):
    data = (
        b"Datum;Bewegungstyp;Avisierungstext;Gutschrift in EUR;Lastschrift in EUR\n"
        b"01.03.2026;Lastschrift;Example;;10.00\n"
    )
    (stmt,) = PostfinanceCsv().parse(data, options)
    assert (stmt.lines[0].currency, stmt.lines[0].amount) == ("EUR", Decimal("-10.00"))


def test_sniff(fixture_bytes):
    assert PostfinanceCsv().sniff("x.csv", fixture_bytes("postfinance/export.csv")) == 1.0
    assert PostfinanceCsv().sniff("x.csv", fixture_bytes("valiant/export.csv")) == 0.0
    assert PostfinancePdf().sniff("x.pdf", fixture_bytes("postfinance/statement.pdf")) >= 0.5
    assert PostfinancePdf().sniff("x.csv", b"a;b") == 0.0
