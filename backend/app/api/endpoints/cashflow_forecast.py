"""Cash-flow projection of the signed-in user's bank accounts: 30, 60 and 90 days ahead, with the
assumptions it rests on. Session only, per user, rate limited."""

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import get_current_user
from app.core.database import get_db
from app.core.ratelimit import FORECAST_LIMIT, limiter
from app.models.user import User
from app.schemas.cashflow_forecast import CashFlowForecast
from app.services import cashflow_forecast

router = APIRouter(prefix="/api/dashboard/cashflow", tags=["cashflow"])


@router.get("/forecast", response_model=CashFlowForecast)
@limiter.limit(FORECAST_LIMIT)
async def get_forecast(
    request: Request,
    days: int = Query(default=90, ge=30, le=90),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CashFlowForecast:
    """Projected balance per account and in total for the next `days` days."""
    return CashFlowForecast.model_validate(await cashflow_forecast.build(db, user, days))
