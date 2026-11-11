"""The review queue: what an import or a live event could not settle on its own."""

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import current_actor
from app.core.database import get_db
from app.ingest import live
from app.models.ledger import Notification
from app.schemas.imports import ReviewQueue
from app.services import review
from app.services.actor import Actor
from app.services.ownership import get_owned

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


class AssignRequest(BaseModel):
    account_id: str


@router.post("/notifications/reparse")
async def reparse_notifications(
    actor: Actor = Depends(current_actor),
    db: AsyncSession = Depends(get_db),
) -> dict[str, int]:
    """Run the live parsers again over every stored unparsed notification (after a pattern change)."""
    result = await live.reparse_unparsed(db, actor.user_id)
    return {
        "checked": result.checked,
        "resolved": result.resolved,
        "still_unparsed": result.still_unparsed,
        "unreadable": result.unreadable,
    }


@router.post("/notifications/{notification_id}/reparse")
async def reparse_notification(
    notification_id: str,
    actor: Actor = Depends(current_actor),
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    """Reparse one unparsed notification. Answers its new status."""
    await get_owned(db, Notification, actor.user_id, notification_id)
    await live.reparse_unparsed(db, actor.user_id, [notification_id])
    note = await get_owned(db, Notification, actor.user_id, notification_id)
    return {"id": note.id, "status": note.status}


@router.post("/notifications/{notification_id}/assign")
async def assign_notification(
    notification_id: str,
    body: AssignRequest,
    actor: Actor = Depends(current_actor),
    db: AsyncSession = Depends(get_db),
) -> dict[str, str | None]:
    """Name the account of an unrouted notification; it is then booked like a routed one."""
    note = await live.assign_account(db, actor.user_id, notification_id, body.account_id)
    return {"id": note.id, "status": note.status, "transaction_id": note.transaction_id}


@router.post("/notifications/{notification_id}/dismiss")
async def dismiss_notification(
    notification_id: str,
    actor: Actor = Depends(current_actor),
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    """Nothing to book: the notification stays on record as ignored."""
    note = await live.dismiss(db, actor.user_id, notification_id)
    return {"id": note.id, "status": note.status}
