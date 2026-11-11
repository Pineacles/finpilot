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
