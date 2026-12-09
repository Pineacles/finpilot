"""Response schemas for monthly/yearly statistics (app.services.stats)."""

from decimal import Decimal

from pydantic import BaseModel

from app.core.money import MoneyOut


class StatsPeriod(BaseModel):
    year: int
    month: int | None = None
    start: str | None = None
    end: str | None = None


class PeriodTotals(BaseModel):
    income: MoneyOut
    expenses: MoneyOut
    txn_count: int
    net: MoneyOut | None = None
    savings_rate: MoneyOut | None = None
    avg_daily_spend: MoneyOut | None = None
    avg_monthly_spend: MoneyOut | None = None
    avg_monthly_income: MoneyOut | None = None


class ComparisonEntry(BaseModel):
    current: MoneyOut
    previous: MoneyOut
    change: MoneyOut
    change_pct: MoneyOut


class CategoryTotal(BaseModel):
    id: str | None
    name: str
    color: str | None
    total: MoneyOut
    count: int


class MerchantTotal(BaseModel):
    merchant: str
    total: MoneyOut
    count: int


class DailySpend(BaseModel):
    date: str
    amount: MoneyOut


class CumulativeSpend(BaseModel):
    date: str
    cumulative: MoneyOut


class BudgetVsActual(BaseModel):
    name: str
    category: str
    budget: MoneyOut
    spent: MoneyOut
    remaining: MoneyOut
    pct: MoneyOut


class RecurringVsDiscretionary(BaseModel):
    recurring: MoneyOut
    discretionary: MoneyOut


class AccountBreakdown(BaseModel):
    name: str
    type: str
    total: MoneyOut
    count: int


class MonthlyStatsResponse(BaseModel):
    period: StatsPeriod
    summary: PeriodTotals
    comparison: dict[str, ComparisonEntry]
    categories: list[CategoryTotal]
    top_merchants: list[MerchantTotal]
    daily_spend: list[DailySpend]
    spending_velocity: list[CumulativeSpend]
    budget_vs_actual: list[BudgetVsActual]
    recurring_vs_discretionary: RecurringVsDiscretionary
    account_breakdown: list[AccountBreakdown]


class MonthlyBreakdown(BaseModel):
    month: int
    income: MoneyOut
    expenses: MoneyOut
    net: MoneyOut


class CategoryTrend(BaseModel):
    month: int
    category: str | None
    total: MoneyOut


class NetWorthPoint(BaseModel):
    date: str
    value: MoneyOut
    pnl: MoneyOut


class YearlyStatsResponse(BaseModel):
    period: StatsPeriod
    summary: PeriodTotals
    comparison: dict[str, ComparisonEntry]
    monthly: list[MonthlyBreakdown]
    categories: list[CategoryTotal]
    category_trends: list[CategoryTrend]
    top_merchants: list[MerchantTotal]
    net_worth_history: list[NetWorthPoint]


# --- Spending per month and net worth over time (statistics page) ---
class MonthCategorySpend(BaseModel):
    category_id: str | None  # null = uncategorized
    name: str
    color_index: int | None  # the category's data hue (0 to 5)
    total: MoneyOut  # booked + pending
    pending: MoneyOut  # the part still pending


class SpendingMonth(BaseModel):
    month: str  # YYYY-MM
    running: bool  # the user's current month: not finished, draw it hatched
    total: MoneyOut
    pending: MoneyOut
    categories: list[MonthCategorySpend]  # largest first


class SpendingLegendEntry(BaseModel):
    category_id: str | None
    name: str
    color_index: int | None
    total: MoneyOut  # over the whole window


class SpendingByMonthResponse(BaseModel):
    currency: str
    level: str  # category | parent
    months: list[SpendingMonth]  # oldest first, one per month of the window, empty months included
    legend: list[SpendingLegendEntry]  # every category seen in the window, largest first


class NetWorthSeriesPoint(BaseModel):
    date: str
    net_worth: MoneyOut  # portfolio + bank + cash + card + held (a card owes: negative)
    portfolio: MoneyOut
    bank: MoneyOut
    cash: MoneyOut
    card: MoneyOut
    held: MoneyOut = Decimal(0)  # pension-like accounts: what was paid in, or the value entered


class NetWorthResponse(BaseModel):
    currency: str
    first_snapshot: str | None  # the portfolio counts 0 before this date (no snapshot yet)
    resolution: str = (
        "daily"  # daily, or weekly (lowest, highest and closing day of each week) for long ranges
    )
    points: list[NetWorthSeriesPoint]  # oldest first


class PaceMonth(BaseModel):
    month: str  # YYYY-MM
    spent: MoneyOut  # up to the same day of that month


class MonthPace(BaseModel):
    """The running month against the same day of earlier months (see `services/month_pace.py`)."""

    month: str  # YYYY-MM, the running month
    day: int  # day of the month today
    spent: MoneyOut  # so far this month
    previous: PaceMonth | None = None  # the month before, up to the same day
    usual: MoneyOut | None = None  # average of the last full months, each up to the same day
    usual_months: int = 0  # how many months the usual is made of (0 to 3)
    vs_previous: MoneyOut | None = None  # spent minus the previous month's figure; null without one
    vs_usual: MoneyOut | None = None  # spent minus the usual; null without one


class DailyPoint(BaseModel):
    day: int  # day of the month, 1 to 31
    spent: MoneyOut  # spent on that day
    total: MoneyOut  # running total up to and including that day


class DailyMonth(BaseModel):
    month: str  # YYYY-MM
    points: list[DailyPoint]  # one per day; the running month stops at today


class DailySpending(BaseModel):
    """Cumulative spending by day of the month, this month against the one before."""

    current: DailyMonth
    previous: DailyMonth
