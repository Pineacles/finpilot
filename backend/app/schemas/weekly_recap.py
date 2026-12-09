from datetime import date
from typing import Literal

from pydantic import BaseModel

from app.core.money import MoneyOut


class RecapCategory(BaseModel):
    category_id: str | None
    name: str
    spent: MoneyOut
    previous: MoneyOut
    change: MoneyOut


class RecapBudget(BaseModel):
    """The weekly share of the monthly budgets (monthly amount times 12, divided by 52)."""

    weekly_share: MoneyOut
    used_pct: MoneyOut
    over: bool


class RecapUnusual(BaseModel):
    transaction_id: str
    date: date
    merchant: str
    amount: MoneyOut
    category_name: str | None
    reason: Literal["large_for_category", "new_merchant_large"]


class RecapUpcoming(BaseModel):
    date: date
    label: str
    amount: MoneyOut  # negative: money out
    kind: Literal["subscription", "recurring", "bill"]


class WeeklyRecap(BaseModel):
    currency: str
    week_start: date  # Monday
    week_end: date  # Sunday
    spent: MoneyOut
    previous_spent: MoneyOut
    change: MoneyOut
    change_pct: MoneyOut | None
    budget: RecapBudget | None
    top_categories: list[RecapCategory]
    unusual: list[RecapUnusual]
    upcoming: list[RecapUpcoming]
    upcoming_days: int
    empty: bool  # nothing was spent in the week or the week before
