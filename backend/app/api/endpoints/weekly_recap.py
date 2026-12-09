"""Weekly recap of the signed-in user: last full week, this week's bills. Session only, per user, rate limited."""

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import get_current_user
from app.core.database import get_db
from app.core.ratelimit import RECAP_LIMIT, limiter
from app.models.user import User
from app.schemas.weekly_recap import WeeklyRecap
from app.services import weekly_recap

router = APIRouter(prefix="/api/dashboard/weekly-recap", tags=["recap"])


@router.get("", response_model=WeeklyRecap)
@limiter.limit(RECAP_LIMIT)
async def get_recap(
    request: Request, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> WeeklyRecap:
    """Spending of the last full week against the week before and the budgets, top categories, unusual
    payments and what is due in the next seven days."""
    return WeeklyRecap.model_validate(await weekly_recap.build(db, user))
