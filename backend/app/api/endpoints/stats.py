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
from app.schemas.stats import (
    MonthlyStatsResponse,
    NetWorthResponse,
    SpendingByMonthResponse,
    YearlyStatsResponse,
)
from app.services import stats as stats_service
from app.services import stats_trend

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


@router.get("/net-worth", response_model=NetWorthResponse)
async def net_worth(
    days: int = Query(default=365, ge=1, le=stats_trend.MAX_DAYS),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Net worth over time: portfolio snapshots plus bank, cash and card balances on each date."""
    return await stats_trend.net_worth_series(db, user.id, days)
