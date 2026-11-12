"""Response model of `GET /api/agent/summary`."""

import datetime as dt

from pydantic import BaseModel

from app.core.money import MoneyOut
from app.schemas.finance import BudgetResponse


class SummaryCategory(BaseModel):
    category_id: str | None
    name: str
    total: MoneyOut
    count: int


class SummaryBill(BaseModel):
    name: str
    amount: MoneyOut
    currency: str
    frequency: str
    due: dt.date


class SummaryAccount(BaseModel):
    id: str
    name: str
    type: str
    currency: str
    balance: MoneyOut  # available: booked plus pending
    owed: MoneyOut | None  # cards only


class FinancialSummary(BaseModel):
    month: str
    currency: str
    income: MoneyOut
    expenses: MoneyOut  # spending: settlements, transfers and void rows never count
    net: MoneyOut
    transaction_count: int
    previous_month_expenses: MoneyOut
    top_categories: list[SummaryCategory]  # at most 10
    budgets: list[BudgetResponse]
    upcoming_bills: list[SummaryBill]  # recurring expenses due within 14 days
    accounts: list[SummaryAccount]
    open_review_items: int  # transactions flagged for review
    next: dict[str, str]  # where the details are
