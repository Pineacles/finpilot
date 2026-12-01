"""Saxo's three-sheet workbook (Transactions, Trades, Bookings) -> one flat sheet (pure).

The Transactions sheet has one row per cash event with the net booked amount in the account
currency, but no quantity or price for trades: those are on the Trades sheet (joined by Trade
ID). Commission, stamp duty, exchange fees, withholding tax and client commission credits are
separate lines on the Bookings sheet (also joined by Trade ID). `merge_saxo` appends the
joined columns to the Transactions rows, so the ordinary profile reader sees one table.
A workbook without a Trades sheet (or a CSV) is left alone.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any

from app.connectors.broker_profiles import norm_header
from app.connectors.broker_values import cell_decimal, cell_text

Sheet = tuple[str, list[list[Any]]]

_EVENT_CCY = re.compile(r"@\s*[\d.,' ]+\s+([A-Za-z]{3})\s*$")
_ADDED = ("Traded Quantity", "Price", "Fees", "Transaction ID")
# The instrument's kind ("Etf", "Stock", ...) sits on whichever sheet lists instruments by symbol.
# It is copied to the Transactions rows under this header, which only the Saxo profile reads.
INSTRUMENT_TYPE_COLUMN = "Saxo Instrument Type"
_TYPE_HEADERS = ("Instrument Type", "Asset Type", "Type")
_MAX_TYPE = 20


def instrument_type_word(raw: Any) -> str | None:
    """Saxo's instrument type as a short lowercase word: etf, stock, bond, fund, cfd, etn, or the
    type's own letters and digits in lower case. None for an empty value."""
    word = re.sub(r"[^a-z0-9]", "", cell_text(raw).lower())
    if not word:
        return None
    if "cfd" in word:
        return "cfd"
    if "etf" in word or word == "exchangetradedfund":
        return "etf"
    if word in ("etn", "exchangetradednote"):
        return "etn"
    if "bond" in word:
        return "bond"
    if "fund" in word:
        return "fund"
    if word in ("stock", "equity", "share", "shares", "commonstock"):
        return "stock"
    return word[:_MAX_TYPE]


def _header(rows: list[list[Any]], needs: tuple[str, ...]) -> tuple[int, dict[str, int]] | None:
    for i, row in enumerate(rows[:40]):
        keys = {norm_header(c): j for j, c in enumerate(row) if c is not None}
        if all(norm_header(n) in keys for n in needs):
            return i, keys
    return None


def _get(row: list[Any], keys: dict[str, int], name: str) -> Any:
    j = keys.get(norm_header(name))
    return row[j] if j is not None and j < len(row) else None


def _dec(value: Any) -> Decimal:
    try:
        return cell_decimal(value) or Decimal(0)
    except ValueError:
        return Decimal(0)


def _instrument_types(sheets: list[Sheet]) -> dict[str, str]:
    """symbol -> type word from every sheet that has an instrument symbol column and a type column."""
    found: dict[str, str] = {}
    for _name, rows in sheets:
        for i, row in enumerate(rows[:40]):
            keys = {norm_header(c): j for j, c in enumerate(row) if c is not None}
            sym_col = keys.get(norm_header("Instrument Symbol"))
            type_col = next((keys[norm_header(h)] for h in _TYPE_HEADERS if norm_header(h) in keys), None)
            if sym_col is None or type_col is None:
                continue
            for body in rows[i + 1 :]:
                symbol = cell_text(body[sym_col] if sym_col < len(body) else None)
                word = instrument_type_word(body[type_col] if type_col < len(body) else None)
                if symbol and word:
                    found.setdefault(symbol, word)
            break
    return found


def merge_saxo(sheets: list[Sheet]) -> list[Sheet]:
    """The sheets with the Transactions sheet enriched; unchanged when it is not a Saxo workbook."""
    tx = next(
        (
            (n, r, h)
            for n, r in sheets
            if (h := _header(r, ("Transaction Type", "Booked Amount", "Trade ID")))
        ),
        None,
    )
    trades = next(
        ((r, h) for _n, r in sheets if (h := _header(r, ("Trade ID", "Traded Quantity", "Price")))), None
    )
    if tx is None or trades is None:
        return sheets
    name, rows, (head, keys) = tx
    t_rows, (t_head, t_keys) = trades
    by_trade: dict[str, tuple[Any, Any]] = {}
    for row in t_rows[t_head + 1 :]:
        tid = cell_text(_get(row, t_keys, "Trade ID"))
        if tid:
            by_trade[tid] = (_get(row, t_keys, "Traded Quantity"), _get(row, t_keys, "Price"))
    costs: dict[str, Decimal] | None = None
    bookings = next(
        ((r, h) for _n, r in sheets if (h := _header(r, ("Trade ID", "Amount Type", "Booked Amount")))), None
    )
    if bookings is not None:
        costs = {}
        b_rows, (b_head, b_keys) = bookings
        for row in b_rows[b_head + 1 :]:
            tid = cell_text(_get(row, b_keys, "Trade ID"))
            if tid and norm_header(cell_text(_get(row, b_keys, "Amount Type"))) != "shareamount":
                costs[tid] = costs.get(tid, Decimal(0)) + _dec(_get(row, b_keys, "Booked Amount"))
    types = _instrument_types(sheets)
    added = (*_ADDED, INSTRUMENT_TYPE_COLUMN) if types else _ADDED
    symbol_col = keys.get(norm_header("Instrument Symbol"))
    width = max(len(r) for r in rows)
    ccy_col = keys.get(norm_header("Instrument currency"))
    out: list[list[Any]] = [*rows[:head], [*rows[head], *([None] * (width - len(rows[head]))), *added]]
    for row in rows[head + 1 :]:
        padded = [*row, *([None] * (width - len(row)))]
        tid = cell_text(_get(row, keys, "Trade ID"))
        qty, price = by_trade.get(tid, (None, None)) if tid else (None, None)
        fees: Decimal | None = None
        if tid and tid in by_trade:
            if costs is not None:
                fees = max(Decimal(0), -costs.get(tid, Decimal(0)))
            else:  # no Bookings sheet: total cost without the conversion cost, which is in the price
                fees = max(
                    Decimal(0),
                    -(_dec(_get(row, keys, "Total cost")) - _dec(_get(row, keys, "Conversion cost"))),
                )
            found = _EVENT_CCY.search(cell_text(_get(row, keys, "Event")))
            if found and ccy_col is not None:
                padded[ccy_col] = found.group(1)  # "GBp" (pence) is written in the event text only
        ref = next(
            (
                v
                for n in ("Trade ID", "Corporate Action Id", "Booking Id", "Bk Record Id")
                if (v := cell_text(_get(row, keys, n)))
            ),
            "",
        )
        extra = [qty, price, fees, ref]
        if types:
            symbol = cell_text(padded[symbol_col]) if symbol_col is not None else ""
            extra.append(types.get(symbol))
        out.append([*padded, *extra])
    return [(n, out) if n == name else (n, r) for n, r in sheets]
