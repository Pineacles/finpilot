"""Trips and the names check."""

from __future__ import annotations

import datetime as dt

from pydantic import BaseModel, Field

from app.core.money import MoneyOut


class TripCandidate(BaseModel):
    currency: str
    country: str
    start_date: dt.date
    end_date: dt.date
    count: int
    total: MoneyOut  # CHF
    suggested_name: str
    transaction_ids: list[str]


class TripPreviewRow(BaseModel):
    id: str
    date: dt.date
    merchant: str
    amount: MoneyOut
    currency: str
    original_amount: MoneyOut | None
    original_currency: str | None
    core: bool  # a payment in the trip's own foreign currency


class TripCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    start_date: dt.date
    end_date: dt.date
    transaction_ids: list[str] = Field(default_factory=list, max_length=2000)
    count_in_averages: bool = False


class TripUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=120)
    start_date: dt.date | None = None
    end_date: dt.date | None = None
    count_in_averages: bool | None = None


class TripTransactions(BaseModel):
    add: list[str] = Field(default_factory=list, max_length=2000)
    remove: list[str] = Field(default_factory=list, max_length=2000)


class TripCategoryTotal(BaseModel):
    name: str
    total: MoneyOut


class TripTransaction(BaseModel):
    id: str
    date: dt.date
    merchant: str
    amount: MoneyOut
    currency: str
    original_amount: MoneyOut | None
    original_currency: str | None


class TripSummary(BaseModel):
    id: str
    name: str
    start_date: dt.date
    end_date: dt.date
    count_in_averages: bool
    count: int
    total: MoneyOut
    days: int
    per_day: MoneyOut
    top_categories: list[TripCategoryTotal]


class TripDetail(TripSummary):
    transactions: list[TripTransaction]


# --- Names check ---
class NameRow(BaseModel):
    key: str
    examples: list[str]  # raw bank texts, up to three
    more_examples: int
    merchant: str
    category_id: str | None
    category_name: str | None
    how: str  # exact | loose | ai | rule | you | none
    loose: bool
    set_by_you: int  # lines whose category the owner chose by hand
    count: int
    total: MoneyOut
    money: MoneyOut  # sum of absolute amounts: what the row weighs
    first_date: dt.date
    last_date: dt.date
    checked: bool


class NameProgress(BaseModel):
    rows: int
    checked: int
    loose: int  # unchecked loose guesses
    money_share_checked: MoneyOut  # 0..1


class NamesResponse(BaseModel):
    progress: NameProgress
    total: int  # rows matching the filter
    rows: list[NameRow]


class NameTransaction(BaseModel):
    id: str
    date: dt.date
    raw: str
    merchant: str
    amount: MoneyOut
    currency: str
    category_source: str | None


class NameTarget(BaseModel):
    key: str | None = Field(default=None, max_length=255)
    transaction_ids: list[str] | None = Field(default=None, max_length=2000)


class NameRename(NameTarget):
    merchant_name: str = Field(min_length=1, max_length=255)
    overwrite_user_set: bool = False


class NameCategory(NameTarget):
    category_id: str
    overwrite_user_set: bool = False


class NameMerge(BaseModel):
    from_key: str = Field(max_length=255)
    into_key: str = Field(max_length=255)
    overwrite_user_set: bool = False


class NameCheckIn(BaseModel):
    keys: list[str] = Field(min_length=1, max_length=500)
    checked: bool = True


class NameResult(BaseModel):
    updated: int = 0
    category_changed: int = 0
    skipped_user_set: int = 0
    merchant_id: str | None = None
    pattern: str | None = None
