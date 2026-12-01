"""Synthetic broker exports for the import tests (no real data)."""

from __future__ import annotations

import datetime as dt
import io

from openpyxl import Workbook


def day(y: int, m: int, d: int) -> dt.datetime:
    """Excel cells carry no timezone, so the fixtures are naive on purpose."""
    return dt.datetime(y, m, d)  # noqa: DTZ001


HEADER = [
    "Transaction ID", "Trade Date", "Event", "Instrument Symbol", "ISIN", "Instrument Description",
    "Quantity", "Price", "Instrument Currency", "Booked Amount Account Currency", "Account Currency",
    "Commission",
]  # fmt: skip
ROWS = [
    [9001, day(2026, 3, 2), "Cash Deposit", None, None, None, None, None, None, 5000, "CHF", None],
    [9002, day(2026, 3, 3), "Buy", "ACME:xnas", "US0000000001", "Acme Corp", 10, 100.5, "USD", -905.5, "CHF", 4.5],
    [9003, day(2026, 3, 9), "Sell", "ACME:xnas", "US0000000001", "Acme Corp", -4, 120, "USD", 430, "CHF", 3],
    [9004, day(2026, 3, 10), "Dividend", "ACME:xnas", "US0000000001", "Acme Corp", None, None, "USD", 2.4, "CHF", None],
    [9005, day(2026, 3, 11), "Custody fee", None, None, None, None, None, None, 1.2, "CHF", None],
    [9006, day(2026, 3, 12), "Currency conversion", None, None, None, None, None, None, -100, "CHF", None],
    [9007, day(2026, 3, 13), "Corporate Action - Stock Split", "ACME:xnas", None, "Acme Corp", 10, None, "USD", None, "CHF", None],
]  # fmt: skip


def make_xlsx(
    rows: list[list[object]], header: list[str] | None = None, sheet: str = "Transactions"
) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = sheet
    for row in [header or HEADER, *rows]:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


SAXO_TYPES = {"ACME:xpar": "Etf", "BETA:xlon": "Stock", "GAMA:xnas": "CfdOnStock"}


def saxo_workbook(
    types: dict[str, str] | None = None, types_on: str = "Transactions", header: str = "Type"
) -> bytes:
    """A three-sheet Saxo workbook in the real layout, all values invented: a deposit, a buy in
    euros, a sell in pence with a commission credit, a dividend with withholding tax and a
    dividend reinvestment. Booked amounts are in CHF and equal the sum of their bookings.

    `types` maps an instrument symbol to its raw Saxo instrument type; it is written as an extra
    column (named `header`) on the sheet `types_on`, next to that sheet's "Instrument Symbol"."""
    tx_head = [
        "Client ID", "Trade Date", "Value Date", "Account ID", "Trade ID", "Position ID", "Corporate Action Id",
        "Bk\xa0Record\xa0Id", "Booking\xa0Id", "Transaction Type", "Event", "Booked Amount", "Currency",
        "Conversion Rate", "Conversion cost", "Total cost", "IBAN", "Instrument", "Instrument Symbol",
        "Instrument ISIN", "Instrument currency",
    ]  # fmt: skip
    cash = ["1", day(2026, 4, 1), day(2026, 4, 1), "A1", "", "p1", "", 501, "b100", "Cash Transfer", "Deposit",
            1000, "CHF", 1, 0, 0, "CH9300762011623852957", "", "", "", "CHF"]  # fmt: skip
    buy = ["1", day(2026, 4, 2), day(2026, 4, 6), "A1", "T1", "p2", "", 502, "", "Trade", "Buy 6 @ 33.48 EUR",
           -190.01, "CHF", 0.93, -0.47, -2.62, "", "Acme Fund", "ACME:xpar", "FR0000000001", "EUR"]  # fmt: skip
    sell = ["1", day(2026, 4, 3), day(2026, 4, 7), "A1", "T2", "p3", "", 503, "", "Trade", "Sell -2 @ 3,223.00 GBp",
            75.1, "CHF", 1.17, -0.1, -0.4, "", "Beta PLC", "BETA:xlon", "GB0000000002", "GBP"]  # fmt: skip
    div = ["1", day(2026, 4, 4), day(2026, 4, 4), "A1", "", "", "C1", 504, "", "Corporate action", "Cash dividend",
           0.24, "CHF", 0.8, 0, 0, "", "Gamma Inc", "GAMA:xnas", "US0000000003", "USD"]  # fmt: skip
    reinv = ["1", day(2026, 4, 5), day(2026, 4, 5), "A1", "", "", "C2", 505, "", "Corporate action",
             "Dividend reinvestment", 0.62, "CHF", 1.07, 0, 0, "", "Beta PLC", "BETA:xlon", "GB0000000002", "GBP"]  # fmt: skip
    trades_head = ["Account ID", "Trade ID", "Event", "Trade execution date", "Traded\xa0Quantity", "Price",
                   "Instrument Symbol", "Instrument currency"]  # fmt: skip
    trades = [
        ["A1", "T1", "Buy 6 @ 33.48 EUR", day(2026, 4, 2), 6, 33.475, "ACME:xpar", "EUR"],
        ["A1", "T2", "Sell -2 @ 3,223.00 GBp", day(2026, 4, 3), -2, 3223, "BETA:xlon", "GBP"],
    ]  # fmt: skip
    book_head = ["Account ID", "Trade ID", "Corporate Action Id", "Event", "Amount Type", "Booked Amount",
                 "Booking date", "Instrument Symbol"]  # fmt: skip
    bookings = [
        ["A1", "", "", "Deposit", "Cash Amount", 1000, day(2026, 4, 1), ""],
        ["A1", "T1", "", "Buy", "Share Amount", -187.86, day(2026, 4, 2), "ACME:xpar"],
        ["A1", "T1", "", "Buy", "Commission", -1.87, day(2026, 4, 2), "ACME:xpar"],
        ["A1", "T1", "", "Buy", "Swiss Stamp Duty Foreign", -0.28, day(2026, 4, 2), "ACME:xpar"],
        ["A1", "T2", "", "Sell", "Share Amount", 76.0, day(2026, 4, 3), "BETA:xlon"],
        ["A1", "T2", "", "Sell", "Commission", -1.5, day(2026, 4, 3), "BETA:xlon"],
        ["A1", "T2", "", "Sell", "UK Stamp Duty", -0.1, day(2026, 4, 3), "BETA:xlon"],
        ["A1", "T2", "", "Sell", "Exchange Fee", -0.05, day(2026, 4, 3), "BETA:xlon"],
        ["A1", "T2", "", "Sell", "Client commission credit", 0.75, day(2026, 4, 3), "BETA:xlon"],
        ["A1", "", "C1", "Cash dividend", "Corporate Actions - Cash Dividends", 0.36, day(2026, 4, 4), "GAMA:xnas"],
        ["A1", "", "C1", "Cash dividend", "Corporate Actions - Withholding Tax", -0.06, day(2026, 4, 4), "GAMA:xnas"],
        ["A1", "", "C1", "Cash dividend", "Additional Swiss Withholding Tax USA", -0.06, day(2026, 4, 4), "GAMA:xnas"],
        ["A1", "", "C2", "Dividend reinvestment", "Corporate Actions - Cash Dividends", 0.62, day(2026, 4, 5), "BETA:xlon"],
    ]  # fmt: skip
    sheets = [
        ("Transactions", tx_head, [cash, buy, sell, div, reinv], 18),
        ("Trades", trades_head, trades, 6),
        ("Bookings", book_head, bookings, 7),
    ]
    wb = Workbook()
    for title, head, body, symbol_col in sheets:
        if types is not None and title == types_on:
            head = [*head, header]
            body = [[*row, types.get(row[symbol_col], "")] for row in body]
        ws = wb.active if title == "Transactions" else wb.create_sheet(title)
        ws.title = title
        for row in [head, *body]:
            ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
