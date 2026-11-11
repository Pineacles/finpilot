"""Request and response shapes for the broker export import."""

import datetime as dt
from typing import Literal

from pydantic import BaseModel

from app.core.money import MoneyOut

EventStatus = Literal["add", "duplicate", "unresolved", "blocked", "unsupported", "no_effect"]


class ImportEventOut(BaseModel):
    row: int
    kind: str
    date: dt.datetime
    symbol: str | None
    ticker: str | None  # what the price feed will be asked for; None for cash events
    isin: str | None
    name: str | None
    quantity: MoneyOut
    price: MoneyOut
    currency: str | None
    amount: MoneyOut | None
    status: EventStatus
    reason: str | None = None


class UnresolvedInstrument(BaseModel):
    key: str  # what to put in `overrides`: the broker symbol, else the ISIN
    symbol: str | None
    isin: str | None
    name: str | None
    reason: str
    events: int


class ImportCounts(BaseModel):
    add: int = 0
    duplicate: int = 0
    unresolved: int = 0
    blocked: int = 0
    unsupported: int = 0
    no_effect: int = 0


class ImportPreview(BaseModel):
    profile: str
    account_id: str
    counts: ImportCounts
    unresolved_instruments: list[UnresolvedInstrument]
    events: list[ImportEventOut]  # capped, see `events_truncated`
    events_truncated: bool = False
    warnings: list[str]


class ImportCommitResult(BaseModel):
    batch_id: str | None  # None when nothing was new
    profile: str
    counts: ImportCounts
    unresolved_instruments: list[UnresolvedInstrument]
    warnings: list[str]


class ImportBatchOut(BaseModel):
    id: str
    account_id: str | None
    connector: str
    filename: str
    rows_total: int
    rows_inserted: int
    rows_duplicate: int
    rows_failed: int
    created_at: dt.datetime
    committed_at: dt.datetime | None


class ImportUndoResult(BaseModel):
    batch_id: str
    removed: int


class ProfileOut(BaseModel):
    code: str
    label: str
    fields: dict[str, list[str]]  # field -> accepted headers
    mapped: bool = False


class SymbolOverrideOut(BaseModel):
    ticker: str
    manual: bool
