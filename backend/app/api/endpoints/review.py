"""The review queue: what an import or a live event could not settle on its own."""

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import current_actor
from app.core.database import get_db
from app.core.money import MoneyIn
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


class RestoreRequest(BaseModel):
    # restore even though a booked row for the same payment exists; both rows are flagged
    confirm_duplicate: bool = False


class AcceptDifferenceRequest(BaseModel):
    reason: str
    amount: MoneyIn | None = None  # the difference the screen showed; refused when it changed meanwhile


class SwapRequest(BaseModel):
    with_id: str | None = None  # the other transaction; default: the competitor the merge log recorded


@router.post("/transactions/{transaction_id}/restore")
async def restore_transaction(
    transaction_id: str,
    body: RestoreRequest | None = None,
    actor: Actor = Depends(current_actor),
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    """Bring a voided transaction back (not in a statement, expired, or deleted by the user).
    Refused with 409 when a booked row for the same payment exists, unless `confirm_duplicate`."""
    row = await review.restore_transaction(
        db, actor.user_id, transaction_id, confirm_duplicate=bool(body and body.confirm_duplicate)
    )
    return {"id": row.id, "status": row.status}


@router.post("/transactions/{transaction_id}/dismiss")
async def dismiss_flag(
    transaction_id: str,
    actor: Actor = Depends(current_actor),
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    """Clear a `possible_duplicate` or `ambiguous_match` flag the user has looked at."""
    row = await review.dismiss_flag(db, actor, transaction_id)
    return {"id": row.id}


@router.post("/transactions/{transaction_id}/move-to-booked")
async def move_to_booked(
    transaction_id: str,
    actor: Actor = Depends(current_actor),
    db: AsyncSession = Depends(get_db),
) -> dict[str, str]:
    """Move the notes and category of a voided, edited pending row onto its booked row."""
    row, target = await review.move_to_booked(db, actor, transaction_id)
    return {"id": row.id, "booked_id": target.id}


@router.post("/batches/{batch_id}/accept-difference")
async def accept_difference(
    batch_id: str,
    body: AcceptDifferenceRequest,
    actor: Actor = Depends(current_actor),
    db: AsyncSession = Depends(get_db),
) -> dict[str, str | None]:
    """Accept the difference of a `mismatch` statement so the chain continues (ledger rows unchanged)."""
    batch = await review.accept_difference(db, actor, batch_id, body.reason, body.amount)
    return {
        "id": batch.id,
        "reconciliation": batch.reconciliation,
        "adjustment": str(batch.adjustment_amount) if batch.adjustment_amount is not None else None,
    }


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
