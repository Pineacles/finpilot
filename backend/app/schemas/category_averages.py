"""Response schemas for the per-category averages and the category page."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

from app.core.money import MoneyOut
from app.schemas.finance import BudgetResponse


class AverageFigures(BaseModel):
    """What one category (or the whole list) did over the window of full months.

    `series` has one entry per full month, oldest first. A month before the user's first counted
    row is `null`: it is not a month without spending, there was no data yet, so it counts in
    neither the average nor the median."""

    monthly_average: MoneyOut
    median_month: MoneyOut
    min_month: MoneyOut
    max_month: MoneyOut
    last_month: MoneyOut
    current_month: MoneyOut
    period_total: MoneyOut
    payments: int
    series: list[MoneyOut | None]


class CategoryBudget(BaseModel):
    """The budget set on this category, in months. `amount` and `period` are as set; `monthly` is
    the same budget per month (weekly x 52 / 12, yearly / 12). A budget counts the category's own
    lines only, so `own_average` is what to compare it with."""

    amount: MoneyOut
    period: str
    monthly: MoneyOut
    own_average: MoneyOut
    state: Literal["under", "over", "on"]


class CategoryAverage(BaseModel):
    category_id: str | None  # null = uncategorized
    name: str
    type: str | None
    parent_id: str | None
    color: str | None
    color_index: int | None
    icon: str | None
    own: AverageFigures  # the category's own lines
    total: AverageFigures  # own lines plus every child (equal to `own` without children)
    share: MoneyOut  # percent of all spending (or income) in the window, by `total`
    budget: CategoryBudget | None = None
    suggested_budget: MoneyOut | None = None  # median month of `total`, rounded up to a sensible step
    # The same rule on `own`: what a budget on this category alone (which counts its own lines only)
    # would be. Plan-from-averages lists categories one by one, so it uses this one.
    own_suggested_budget: MoneyOut | None = None
    children: list[CategoryAverage] = []


class CategoryAveragesResponse(BaseModel):
    currency: str
    kind: Literal["expense", "income"]
    months: int  # months asked for
    months_counted: int  # full months with data behind them (fewer for a new user)
    window_start: str  # YYYY-MM of the oldest full month
    window_end: str  # YYYY-MM of the newest full month
    current_month: str  # YYYY-MM of the running month
    month_labels: list[str]  # YYYY-MM per `series` entry
    total: AverageFigures
    categories: list[CategoryAverage]


class CategoryMonth(BaseModel):
    month: str
    total: MoneyOut
    running: bool


class CategoryMerchant(BaseModel):
    merchant: str
    total: MoneyOut
    payments: int


class CategoryChild(BaseModel):
    category_id: str
    name: str
    color_index: int | None
    total_in_period: MoneyOut
    this_month: MoneyOut
    monthly_average: MoneyOut


class CategoryDetailCategory(BaseModel):
    id: str
    name: str
    type: str
    icon: str | None
    color: str | None
    color_index: int | None
    parent_id: str | None
    parent_name: str | None


class CategoryDetailResponse(BaseModel):
    currency: str
    kind: Literal["expense", "income"]
    category: CategoryDetailCategory
    months: int
    this_month: MoneyOut
    last_month: MoneyOut
    monthly_average: MoneyOut
    median_month: MoneyOut
    period_total: MoneyOut
    payments: int
    months_list: list[CategoryMonth]
    top_merchants: list[CategoryMerchant]
    children: list[CategoryChild]
    own_this_month: MoneyOut
    budgets: list[BudgetResponse]
    suggested_budget: MoneyOut | None


CategoryAverage.model_rebuild()
