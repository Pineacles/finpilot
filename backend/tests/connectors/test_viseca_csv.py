from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.connectors.base import AccountKind, ParseError, ParseOptions, TxnKind
from app.connectors.viseca_csv import VisecaCsv

CONNECTOR = VisecaCsv()


@pytest.fixture
def lines(fixture_bytes, options):
    (stmt,) = CONNECTOR.parse(fixture_bytes("viseca/export.csv"), options)
    return {line.external_ref: line for line in stmt.lines}


def test_purchase_negative(lines):
    purchase = lines["TX0001"]
    assert purchase.amount == Decimal("-24.50")
    assert purchase.date == date(2026, 2, 18)
    assert purchase.state == "BOOKED"
    assert purchase.merchant_raw == "Example Grocer"
    assert purchase.description == "Purchase - Zurich"
    assert purchase.hint_kind is None
    assert lines["TX0002"].state == "BILLED"


def test_payment_row_hint_settlement(lines):
    payment = lines["TX0005"]
    assert payment.amount == Decimal("300.00")
    assert payment.hint_kind is TxnKind.SETTLEMENT


def test_fee_and_interest_rows_are_regular(lines):
    fee, interest = lines["TX0006"], lines["TX0007"]
    assert (fee.merchant_raw, fee.hint_kind) == ("Viseca fee", TxnKind.REGULAR)
    assert (interest.merchant_raw, interest.hint_kind) == ("Viseca interest", TxnKind.REGULAR)
    assert fee.amount == Decimal("-3.00")


def test_foreign_currency_original_amount(lines):
    hotel = lines["TX0003"]
    assert hotel.amount == Decimal("-50.00")
    assert (hotel.original_amount, hotel.original_currency) == (Decimal("-45.00"), "EUR")
    assert lines["TX0001"].original_amount is None


def test_pending_states_skipped(fixture_bytes, options):
    (stmt,) = CONNECTOR.parse(fixture_bytes("viseca/export.csv"), options)
    assert "TX0004" not in {line.external_ref for line in stmt.lines}
    assert len(stmt.lines) == 6
    assert any("not booked yet" in w for w in stmt.warnings)
    assert "Example Cafe" not in " ".join(stmt.warnings)


def test_account_hint_and_period(fixture_bytes, options):
    (stmt,) = CONNECTOR.parse(fixture_bytes("viseca/export.csv"), options)
    assert stmt.account.kind is AccountKind.CARD
    assert stmt.account.institution == "Viseca"
    assert stmt.account.currency == "CHF"
    assert (stmt.period_start, stmt.period_end) == (date(2026, 2, 18), date(2026, 2, 26))


def test_card_last4_from_masked_column(options):
    data = (
        b"TransactionId,Date,Amount,Currency,MerchantName,CardNumber,StateType\n"
        b"T1,2026-03-01,5.00,CHF,Example Shop,XXXX XXXX XXXX 4321,BOOKED\n"
    )
    (stmt,) = CONNECTOR.parse(data, options)
    assert stmt.lines[0].card_last4 == "4321"
    assert stmt.account.card_last4 == "4321"


def test_opaque_card_id_is_not_last4(options):
    data = b"TransactionId;Date;Amount;MerchantName;CardId\nT1;01/03/2026;5.00;Shop;9f3a-8812\n"
    (stmt,) = CONNECTOR.parse(data, options)
    assert stmt.lines[0].card_last4 is None


def test_unknown_headers_raise(options):
    with pytest.raises(ParseError) as err:
        CONNECTOR.parse(b"Foo;Bar;Baz\n1;2;3\n", options)
    assert "TransactionId" in err.value.message


def test_unreadable_row_is_skipped_with_warning(options):
    data = b"TransactionId;Date;Amount;MerchantName\nT1;not-a-date;5.00;Shop\nT2;01/03/2026;7.00;Shop\n"
    (stmt,) = CONNECTOR.parse(data, options)
    assert [line.external_ref for line in stmt.lines] == ["T2"]
    assert any("unreadable" in w for w in stmt.warnings)


def test_empty_and_caps(options):
    with pytest.raises(ParseError):
        CONNECTOR.parse(b"  \n", options)
    rows = b"TransactionId;Date;Amount;MerchantName\n" + b"T;01/03/2026;1.00;S\n" * 10
    with pytest.raises(ParseError):
        CONNECTOR.parse(rows, ParseOptions(max_rows=5))


def test_sniff(fixture_bytes):
    assert CONNECTOR.sniff("x.csv", fixture_bytes("viseca/export.csv")) == 1.0
    assert CONNECTOR.sniff("x.csv", fixture_bytes("valiant/export.csv")) == 0.0
