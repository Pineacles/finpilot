"""Normalized portfolio events: what a broker's transaction export is reduced to (pure)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from enum import StrEnum

from pydantic import BaseModel, Field


class EventKind(StrEnum):
    BUY = "buy"
    SELL = "sell"
    DEPOSIT = "deposit"
    WITHDRAWAL = "withdrawal"
    DIVIDEND = "dividend"
    FEE = "fee"
    INTEREST = "interest"
    FX_CONVERSION = "fx_conversion"  # recognised, no portfolio effect (cash is one currency)
    CORPORATE_ACTION = "corporate_action"  # splits, mergers, transfers: not supported
    UNSUPPORTED = "unsupported"  # a row type nobody mapped


APPLIED_KINDS = frozenset(
    {
        EventKind.BUY,
        EventKind.SELL,
        EventKind.DEPOSIT,
        EventKind.WITHDRAWAL,
        EventKind.DIVIDEND,
        EventKind.FEE,
        EventKind.INTEREST,
    }
)
TRADE_KINDS = frozenset({EventKind.BUY, EventKind.SELL})
CASH_ONLY_KINDS = frozenset({EventKind.DEPOSIT, EventKind.WITHDRAWAL})


class PortfolioEvent(BaseModel, frozen=True):
    """One row of the export. Amounts are exact decimals, dates are aware UTC."""

    row_no: int  # 1-based row of the file (the header row counts)
    kind: EventKind
    executed_at: dt.datetime
    symbol: str | None = None  # the broker's identifier as written, e.g. "AAPL:xnas"
    isin: str | None = None
    name: str | None = None
    quantity: Decimal = Decimal(0)  # shares, never negative
    price: Decimal = Decimal(0)  # per share, in `instrument_currency` (a subunit code means subunits)
    instrument_currency: str | None = None
    amount: Decimal | None = None  # signed cash effect in the account currency (buy < 0)
    account_currency: str | None = None
    fees: Decimal = Decimal(0)  # account currency, already part of `amount`
    external_ref: str  # idempotency key: the broker's id plus the kind, else a content hash
    raw_type: str = ""  # what the file called the row, trimmed
    instrument_type: str | None = None  # the instrument's kind as a lowercase word (etf, stock, ...)


class ParsedExport(BaseModel, frozen=True):
    profile: str
    events: list[PortfolioEvent]  # oldest first, file order kept for equal dates
    warnings: list[str] = Field(default_factory=list)
    rows_total: int = 0
