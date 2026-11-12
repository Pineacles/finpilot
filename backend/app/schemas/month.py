"""Response of the dashboard month tile (`GET /api/dashboard/month-summary`)."""

from datetime import date

from pydantic import BaseModel

from app.core.money import MoneyOut


class MonthSpent(BaseModel):
    total: MoneyOut  # booked + pending
    pending: MoneyOut  # the part still pending
    booked: MoneyOut


class DueItem(BaseModel):
    id: str
    name: str
    amount: MoneyOut
    currency: str
    frequency: str
    due_date: date


class StillDue(BaseModel):
    total: MoneyOut
    items: list[DueItem]


class CardBill(BaseModel):
    """What is owed on one card. Never added to `spent`: a card purchase is spending on the day it is
    made, the bill is only how it gets paid."""

    account_id: str
    name: str
    currency: str
    owed: MoneyOut
    owed_pending: MoneyOut
    owed_confirmed: MoneyOut
    owed_estimated: MoneyOut


class MonthSummary(BaseModel):
    month: str  # YYYY-MM, the user's current month
    as_of: date  # today in the user's timezone
    currency: str
    spent: MonthSpent
    cards: list[CardBill]
    monthly_plan: MoneyOut | None = None
    payday: int | None = None  # the configured day of the month
    period_start: date | None = None  # the payday on or before today: the pay period's first day
    spent_period: MonthSpent | None = None  # spent from period_start to today: what safe_to_spend uses
    next_payday: date | None = None  # the next payday on or after today, weekend moved to the Friday before
    days_to_payday: int | None = None
    still_due: StillDue | None = None  # fixed items due from today until payday; null without a payday
    safe_to_spend: MoneyOut | None = (
        None  # plan - spent_period - still due; null until payday and plan are set
    )
    needs_setup: list[str] = []  # settings still empty: "payday", "monthly_spending_plan"
