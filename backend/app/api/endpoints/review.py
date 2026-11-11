"""The review queue: what an import or a live event could not settle on its own."""

from fastapi import APIRouter, Depends
from pydantic import BaseModel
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


class SwapRequest(BaseModel):
    with_id: str | None = None  # the other transaction; default: the competitor the merge log recorded


@router.post("/transactions/{transaction_id}/restore")
async def restore_transaction(
    transaction_id: str,
    actor: Actor = Depends(current_actor),
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    """Bring a voided transaction back (not in a statement, expired, or deleted by the user)."""
    row = await review.restore_transaction(db, actor.user_id, transaction_id)
    return {"id": row.id, "status": row.status}


@router.post("/transactions/{transaction_id}/swap-match")
async def swap_match(
    transaction_id: str,
    body: SwapRequest | None = None,
    actor: Actor = Depends(current_actor),
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    """Resolve an `ambiguous_match`: give the statement line to the competing transaction."""
    a, b = await review.swap_match(db, actor.user_id, transaction_id, body.with_id if body else None)
    return {"first": a.id, "second": b.id}
