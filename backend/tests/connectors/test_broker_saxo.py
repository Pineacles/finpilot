"""The Saxo three-sheet workbook: trades get quantity, price and fees from the other sheets."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.connectors.broker_events import EventKind
from app.connectors.broker_export import parse_export
from app.connectors.broker_saxo import instrument_type_word
from tests.fixtures.broker import SAXO_TYPES, saxo_workbook


def _events():
    return parse_export(saxo_workbook(), "Transactions_1_2026.xlsx")


def test_every_row_is_understood_and_nothing_is_skipped():
    parsed = _events()
    assert [e.kind for e in parsed.events] == [
        EventKind.DEPOSIT, EventKind.BUY, EventKind.SELL, EventKind.DIVIDEND, EventKind.DIVIDEND,
    ]  # fmt: skip
    assert parsed.warnings == []


def test_cash_is_the_sum_of_the_booked_amounts():
    total = sum(e.amount for e in _events().events if e.amount is not None)
    assert total == Decimal("1000") - Decimal("190.01") + Decimal("75.1") + Decimal("0.24") + Decimal("0.62")


def test_buy_takes_quantity_price_and_fees_from_the_trades_and_bookings_sheets():
    buy = _events().events[1]
    assert (buy.symbol, buy.quantity, buy.price, buy.instrument_currency) == (
        "ACME:xpar",
        6,
        Decimal("33.475"),
        "EUR",
    )
    assert buy.fees == Decimal("2.15")  # commission and stamp duty; the conversion cost is in the price
    assert buy.amount == Decimal("-190.01") and buy.account_currency == "CHF"


def test_sell_in_pence_keeps_the_subunit_and_a_commission_credit_reduces_the_fees():
    sell = _events().events[2]
    assert sell.kind == EventKind.SELL and sell.quantity == 2
    assert sell.instrument_currency == "GBp" and sell.price == Decimal(3223)
    assert sell.fees == Decimal("0.90")  # 1.50 + 0.10 + 0.05 - 0.75
    assert sell.amount == Decimal("75.1")


def test_dividends_are_booked_net_of_withholding_tax_and_reinvestment_is_a_dividend():
    div, reinv = _events().events[3:]
    assert (div.amount, reinv.amount) == (Decimal("0.24"), Decimal("0.62"))
    assert div.symbol == "GAMA:xnas" and reinv.kind == EventKind.DIVIDEND


def test_refs_come_from_the_trade_corporate_action_or_booking_id():
    refs = [e.external_ref for e in _events().events]
    assert refs == ["b100:deposit", "T1:buy", "T2:sell", "C1:dividend", "C2:dividend"]


def test_a_transactions_sheet_alone_still_reads_cash_rows(tmp_path):
    import io

    from openpyxl import load_workbook

    wb = load_workbook(io.BytesIO(saxo_workbook()))
    del wb["Trades"], wb["Bookings"]
    buf = io.BytesIO()
    wb.save(buf)
    parsed = parse_export(buf.getvalue(), "x.xlsx")
    assert [e.kind for e in parsed.events if e.kind != EventKind.BUY and e.kind != EventKind.SELL] == [
        EventKind.DEPOSIT, EventKind.DIVIDEND, EventKind.DIVIDEND,
    ]  # fmt: skip
    assert parsed.warnings  # the two trades have no quantity


def test_saxo_exchange_ids_map_to_price_feed_tickers_without_overrides():
    from app.services.market.symbols import resolve_symbol

    wanted = {
        "SSAC:xswx": "SSAC.SW", "EIMI:xswx": "EIMI.SW", "CL2:xpar": "CL2.PA", "IUSN:xetr": "IUSN.DE",
        "CDR:xwar": "CDR.WA", "SONY:xnys": "SONY", "XIACY:xnas": "XIACY", "GOOGL:xnas": "GOOGL",
    }  # fmt: skip
    assert {k: resolve_symbol(k, None).ticker for k in wanted} == wanted


def _types(**kwargs):
    parsed = parse_export(saxo_workbook(SAXO_TYPES, **kwargs), "Transactions_1_2026.xlsx")
    return [(e.symbol, e.instrument_type) for e in parsed.events]


def test_the_type_column_is_carried_per_instrument_and_cash_rows_have_none():
    assert _types() == [
        (None, None),
        ("ACME:xpar", "etf"),
        ("BETA:xlon", "stock"),
        ("GAMA:xnas", "cfd"),
        ("BETA:xlon", "stock"),
    ]


@pytest.mark.parametrize(("sheet", "header"), [("Trades", "Type"), ("Transactions", "Instrument Type")])
def test_the_type_is_found_on_any_sheet_with_an_instrument_symbol_column(sheet, header):
    found = dict(_types(types_on=sheet, header=header))
    # the Trades sheet only lists traded instruments, so the dividend instrument has no type there
    assert found["ACME:xpar"] == "etf" and found["BETA:xlon"] == "stock"


def test_a_workbook_without_the_column_has_no_instrument_types():
    assert all(e.instrument_type is None for e in _events().events)


def test_the_type_column_does_not_change_the_event_columns():
    plain = [
        e.model_copy(update={"instrument_type": None})
        for e in parse_export(saxo_workbook(SAXO_TYPES), "t.xlsx").events
    ]
    assert plain == _events().events


@pytest.mark.parametrize(
    ("raw", "word"),
    [
        ("Etf", "etf"),
        ("ETF", "etf"),
        ("Stock", "stock"),
        ("CfdOnStock", "cfd"),
        ("CfdOnEtf", "cfd"),
        ("Bond", "bond"),
        ("CorporateBond", "bond"),
        ("MutualFund", "fund"),
        ("Fund", "fund"),
        ("Etn", "etn"),
        ("Warrant", "warrant"),
        ("Structured Product", "structuredproduct"),
        ("", None),
        ("  ", None),
        (None, None),
    ],
)
def test_instrument_type_values_map_to_short_lowercase_words(raw, word):
    assert instrument_type_word(raw) == word
