"""Broker transaction export parser: Excel and CSV, the Saxo profile, the mapped mode, file safety."""

from __future__ import annotations

import datetime as dt
import io
import zipfile
from decimal import Decimal

import pytest
from openpyxl import Workbook

from app.connectors import broker_xlsx
from app.connectors.base import ParseError, ParseOptions
from app.connectors.broker_events import EventKind
from app.connectors.broker_export import parse_export
from app.connectors.broker_profiles import SAXO_TRANSACTIONS, BrokerMapping
from tests.fixtures.broker import HEADER, ROWS, day, make_xlsx


def test_saxo_xlsx_events():
    parsed = parse_export(make_xlsx(ROWS), "transactions.xlsx", account_currency="CHF")
    by = {e.external_ref: e for e in parsed.events}
    assert parsed.profile == "saxo_transactions"
    assert [e.kind for e in parsed.events] == [
        EventKind.DEPOSIT, EventKind.BUY, EventKind.SELL, EventKind.DIVIDEND,
        EventKind.FEE, EventKind.FX_CONVERSION, EventKind.CORPORATE_ACTION,
    ]  # fmt: skip
    buy = by["9002:buy"]
    assert (buy.symbol, buy.isin, buy.quantity, buy.price) == (
        "ACME:xnas",
        "US0000000001",
        10,
        Decimal("100.5"),
    )
    assert (buy.amount, buy.fees, buy.instrument_currency, buy.account_currency) == (
        Decimal("-905.5"), Decimal("4.5"), "USD", "CHF",
    )  # fmt: skip
    sell = by["9003:sell"]
    assert sell.quantity == 4 and sell.amount == Decimal("430")  # negative quantity is still 4 shares sold
    assert by["9001:deposit"].amount == Decimal("5000")
    assert by["9005:fee"].amount == Decimal("-1.2")
    assert all(e.executed_at.tzinfo is not None for e in parsed.events)
    assert any("not applied" in w for w in parsed.warnings)


def test_csv_with_other_header_spelling_matches_the_same_events():
    header = "transaction_id;TRADE DATE;event;instrument symbol;isin;Quantity;price;currency;booked amount;Account  Currency"
    lines = [
        "1;03.03.2026;Buy;ACME:xnas;US0000000001;10;100.50;USD;-905.50;CHF",
        "2;09.03.2026;Sell;ACME:xnas;US0000000001;-4;120;USD;430;CHF",
    ]
    parsed = parse_export("\n".join([header, *lines]).encode(), "export.csv")
    assert [(e.kind, e.quantity, e.price, e.amount) for e in parsed.events] == [
        (EventKind.BUY, 10, Decimal("100.50"), Decimal("-905.50")),
        (EventKind.SELL, 4, Decimal(120), Decimal(430)),
    ]
    assert parsed.events[0].executed_at == dt.datetime(2026, 3, 3, tzinfo=dt.UTC)


def test_header_row_may_follow_a_preamble():
    rows = [["Transactions report"], [], HEADER, *ROWS[:2]]
    wb = Workbook()
    ws = wb.active
    for r in rows:
        ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    parsed = parse_export(buf.getvalue(), "t.xlsx")
    assert len(parsed.events) == 2
    assert parsed.events[0].row_no == 4  # the file's own row number


def test_unknown_headers_list_what_was_found_and_what_is_missing():
    data = make_xlsx([[1, 2]], header=["Foo", "Bar"])
    with pytest.raises(ParseError) as err:
        parse_export(data, "t.xlsx")
    message = str(err.value)
    assert "Foo" in message and "Bar" in message
    assert "date" in message and "type" in message
    assert "aliases" in message


def test_mapped_mode_uses_the_users_columns():
    mapping = BrokerMapping(
        columns={"date": "Day", "type": "What", "symbol": "Ticker", "quantity": "Qty", "price": "Px", "amount": "Cash"},
        date_format="%Y-%m-%d",
        decimal_separator=",",
        type_map={"kauf": "buy", "verkauf": "sell"},
        account_currency="eur",
    )  # fmt: skip
    csv = 'Day,What,Ticker,Qty,Px,Cash\n2026-03-03,Kauf,SAP.DE,"2,5","100,25","-250,63"\n2026-03-04,Verkauf,SAP.DE,1,110,110\n'
    parsed = parse_export(csv.encode(), "x.csv", mapping=mapping)
    assert parsed.profile == "mapped_export"
    buy, sell = parsed.events
    assert (buy.kind, buy.quantity, buy.price, buy.amount, buy.account_currency) == (
        EventKind.BUY, Decimal("2.5"), Decimal("100.25"), Decimal("-250.63"), "EUR",
    )  # fmt: skip
    assert sell.kind == EventKind.SELL and sell.amount == Decimal(110)


def test_mapped_mode_requires_date_and_type():
    with pytest.raises(ValueError, match="map at least"):
        BrokerMapping(columns={"date": "Day"})


def test_mapped_column_missing_from_the_file_is_reported():
    mapping = BrokerMapping(columns={"date": "Day", "type": "Nope"})
    with pytest.raises(ParseError, match="Headers found"):
        parse_export(b"Day,Other\n2026-01-01,x\n", "x.csv", mapping=mapping)


def test_ids_are_unique_per_kind_and_exact_duplicates_collapse():
    rows = [
        [7, day(2026, 3, 3), "Buy", "ACME:xnas", None, None, 1, 10, "USD", -10, "CHF", 1],
        [7, day(2026, 3, 3), "Commission", None, None, None, None, None, None, -1, "CHF", None],
        [
            7,
            day(2026, 3, 3),
            "Buy",
            "ACME:xnas",
            None,
            None,
            1,
            10,
            "USD",
            -10,
            "CHF",
            1,
        ],  # same row twice
    ]
    parsed = parse_export(make_xlsx(rows), "t.xlsx")
    assert [e.external_ref for e in parsed.events] == ["7:buy", "7:fee"]
    assert any("duplicate" in w for w in parsed.warnings)


def test_rows_without_ids_hash_and_count_repeats():
    header = ["Date", "Type", "Symbol", "Quantity", "Price", "Amount"]
    row = [day(2026, 3, 3), "Buy", "ACME:xnas", 1, 10, -10]
    parsed = parse_export(make_xlsx([row, row, [*row[:3], 2, 10, -20]], header=header), "t.xlsx")
    refs = [e.external_ref for e in parsed.events]
    assert len(set(refs)) == 3
    assert refs[0].startswith("h:") and refs[1] == refs[0] + "#2"
    again = parse_export(make_xlsx([row], header=header), "t.xlsx")
    assert again.events[0].external_ref == refs[0]  # an overlapping export derives the same key


def test_rows_that_cannot_be_read_are_skipped_with_row_numbers_only():
    rows = [
        [1, "not a date", "Buy", "ACME:xnas", None, None, 1, 10, "USD", -10, "CHF", 0],
        [2, day(2026, 3, 3), "Buy", "ACME:xnas", None, None, None, 10, "USD", -10, "CHF", 0],
        [3, day(2026, 3, 3), "Buy", "ACME:xnas", None, None, 1, 10, "USD", -10, "CHF", 0],
    ]
    parsed = parse_export(make_xlsx(rows), "t.xlsx")
    assert [e.external_ref for e in parsed.events] == ["3:buy"]
    assert any("rows 2" in w for w in parsed.warnings) and any("rows 3" in w for w in parsed.warnings)
    assert not any("ACME" in w for w in parsed.warnings)


def test_formula_cells_are_never_evaluated():
    rows = [[1, day(2026, 3, 3), "Cash Deposit", None, None, None, None, None, None, "=1+1", "CHF", None]]
    # openpyxl stores no cached result for a formula: the cell reads as empty, the row is skipped.
    parsed = parse_export(make_xlsx(rows), "t.xlsx")
    assert parsed.events == []
    assert any("no amount" in w for w in parsed.warnings)


def _zip_with(extra: dict[str, bytes], base: bytes) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(base)) as src, zipfile.ZipFile(out, "w") as dst:
        for item in src.infolist():
            dst.writestr(item, src.read(item.filename))
        for name, body in extra.items():
            dst.writestr(name, body)
    return out.getvalue()


def test_macro_enabled_workbooks_are_refused():
    base = make_xlsx(ROWS)
    with pytest.raises(ParseError, match=r"[Mm]acro"):
        parse_export(_zip_with({"xl/vbaProject.bin": b"x"}, base), "t.xlsx")
    with pytest.raises(ParseError, match=r"[Mm]acro"):
        parse_export(base, "t.xlsm")


def test_legacy_xls_is_refused():
    with pytest.raises(ParseError, match="xls"):
        parse_export(b"\xd0\xcf\x11\xe0" + b"0" * 100, "t.xls")


def test_row_sheet_and_unpacked_size_caps(monkeypatch):
    with pytest.raises(ParseError, match="Too many rows"):
        parse_export(make_xlsx(ROWS), "t.xlsx", options=ParseOptions(max_rows=3))
    wb = Workbook()
    for i in range(broker_xlsx.MAX_SHEETS + 1):
        wb.create_sheet(f"S{i}")
    buf = io.BytesIO()
    wb.save(buf)
    with pytest.raises(ParseError, match="sheets"):
        parse_export(buf.getvalue(), "t.xlsx")
    monkeypatch.setattr(broker_xlsx, "MAX_UNPACKED_BYTES", 100)
    with pytest.raises(ParseError, match="unpacked"):
        parse_export(make_xlsx(ROWS), "t.xlsx")
    with pytest.raises(ParseError, match="too large"):
        parse_export(make_xlsx(ROWS), "t.xlsx", options=ParseOptions(max_bytes=100))


def test_not_a_workbook_and_empty_files():
    with pytest.raises(ParseError):
        parse_export(b"PK\x03\x04garbage", "t.xlsx")
    with pytest.raises(ParseError, match="empty"):
        parse_export(b"  \n", "t.csv")


def test_profile_is_data_the_owner_can_extend():
    extended = SAXO_TRANSACTIONS.model_copy(
        update={
            "aliases": {
                **SAXO_TRANSACTIONS.aliases,
                "date": ("Buchungsdatum", *SAXO_TRANSACTIONS.aliases["date"]),
            }
        }
    )
    csv = "Buchungsdatum,Event,Amount\n2026-03-02,Cash Deposit,100\n"
    assert parse_export(csv.encode(), "x.csv", profile=extended).events[0].kind == EventKind.DEPOSIT
    with pytest.raises(ParseError):
        parse_export(csv.encode(), "x.csv")
