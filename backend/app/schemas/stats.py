"""Response schemas for monthly/yearly statistics (app.services.stats_service)."""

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
