"""Statistics endpoints: monthly and yearly aggregated data.

Business logic lives in app.services.stats; this router just calls
into it and shapes the HTTP response.
"""

from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import get_current_user
from app.core.database import get_db
from app.models.user import User
from app.schemas.category_averages import CategoryAveragesResponse, CategoryDetailResponse
from app.schemas.merchant_stats import MerchantSpendingResponse
from app.schemas.stats import (
    DailySpending,
    MonthlyStatsResponse,
    MonthPace,
    NetWorthResponse,
    SpendingByMonthResponse,
    YearlyStatsResponse,
)
from app.services import category_averages, merchant_stats, month_pace, stats_trend
from app.services import stats as stats_service

router = APIRouter(prefix="/api/dashboard/stats", tags=["stats"])


@router.get("/monthly", response_model=MonthlyStatsResponse)
async def monthly_stats(
    year: int | None = Query(default=None, ge=1900, le=2200),
    month: int | None = Query(default=None, ge=1, le=12),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await stats_service.monthly_stats(db, user.id, year=year, month=month)


@router.get("/yearly", response_model=YearlyStatsResponse)
async def yearly_stats(
    year: int | None = Query(default=None, ge=1900, le=2200),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await stats_service.yearly_stats(db, user.id, year=year)


@router.get("/spending-by-month", response_model=SpendingByMonthResponse)
async def spending_by_month(
    months: int = Query(default=6, ge=1, le=stats_trend.MAX_MONTHS),
    level: Literal["category", "parent"] = "category",
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Spending per month by category for the last `months` months. Transfers and card bill
    settlements are excluded; pending purchases count and are reported in `pending`; the user's
    current month has `running: true`."""
    return await stats_trend.spending_by_month(db, user.id, months, level=level)


@router.get("/merchants", response_model=MerchantSpendingResponse)
async def merchants(
    months: int = Query(default=6, ge=1, le=merchant_stats.MAX_MONTHS),
    limit: int = Query(default=50, ge=1, le=200),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Spending per merchant over the last `months` months (the running one included): total, payments,
    average, share and one amount per month. Same rules as the spending breakdowns."""
    return await merchant_stats.spending_by_merchant(db, user.id, months, limit=limit)


@router.get("/month-pace", response_model=MonthPace)
async def month_pace_route(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """This month's spending so far against the same day of last month and the usual of the last three
    full months. A fair pace: fixed costs land early, so a straight-line projection misleads."""
    return await month_pace.month_pace(db, user.id)


@router.get("/daily", response_model=DailySpending)
async def daily_spending_route(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Running spending by day of the month: this month up to today and all of last month."""
    return await month_pace.daily_spending(db, user.id)


@router.get("/net-worth", response_model=NetWorthResponse)
async def net_worth(
    days: int = Query(default=365, ge=1, le=stats_trend.MAX_DAYS),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Net worth over time: portfolio snapshots plus bank, cash and card balances on each date."""
    return await stats_trend.net_worth_series(db, user.id, days)


@router.get("/category-averages", response_model=CategoryAveragesResponse)
async def category_averages_route(
    months: int = Query(default=category_averages.DEFAULT_MONTHS, ge=1, le=category_averages.MAX_MONTHS),
    kind: Literal["expense", "income"] = "expense",
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Average per month of every category over the last `months` full months (the running month is
    reported beside it), with budget and a suggested budget. Same rules as every other total."""
    return await category_averages.category_averages(db, user.id, months=months, kind=kind)


@router.get("/categories/{category_id}", response_model=CategoryDetailResponse)
async def category_detail(
    category_id: str,
    months: int = Query(default=12, ge=1, le=category_averages.MAX_MONTHS),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """One category for its page: this and last month, the average, a figure per month, the
    receivers it was paid to, its children and its budgets."""
    return await category_averages.category_detail(db, user.id, category_id, months=months)
