"""The review queue: what an import or a live event could not settle on its own."""

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import current_actor
from app.core.database import get_db
from app.schemas.imports import ReviewQueue
from app.services import review
from app.services.actor import Actor

router = APIRouter(prefix="/api/review", tags=["review"])


@router.get("", response_model=ReviewQueue)
async def get_review_queue(
    actor: Actor = Depends(current_actor),
    db: AsyncSession = Depends(get_db),
) -> ReviewQueue:
    return await review.get_queue(db, actor.user_id)
