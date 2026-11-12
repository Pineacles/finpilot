"""`POST /api/agent/review/{item_id}/resolve`: the review actions an assistant may take.

Allowed: restore a voided or deleted transaction, dismiss a duplicate or ambiguity flag, move an
edited row to its booked twin, swap an ambiguous match, and for unrouted or unparsed notifications
assign an account or dismiss them. Not allowed, on purpose: accepting a statement difference,
resolving a card bill mismatch and configuring settlement. Those decide what the books say and stay
with the user. Nothing commits here; the audit row is written in the same transaction.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Invalid
from app.ingest import expire, live
from app.models.ledger import Notification, Transaction
from app.schemas.agent import ReviewResolve, ReviewResolved
from app.services import audit, review
from app.services.actor import Actor
from app.services.ownership import get_owned

_VOID_REASON = {"deleted_transaction": expire.DELETED_BY_USER, "expired_pending": expire.EXPIRED}
_TRANSACTION_ACTIONS = {"restore", "dismiss", "move_to_booked", "swap_match"}
_NOTIFICATION_ACTIONS = {"assign_account", "dismiss"}


async def _restore(db: AsyncSession, actor: Actor, item_id: str, body: ReviewResolve) -> ReviewResolved:
    row = await get_owned(db, Transaction, actor.user_id, item_id)
    wanted = _VOID_REASON.get(body.kind)
    if wanted is not None and row.void_reason != wanted:
        raise Invalid(f"This transaction is not a {body.kind.replace('_', ' ')}")
    before = audit.snapshot(row, ("status", "void_reason"))
    row = await review.restore_transaction(
        db, actor.user_id, item_id, confirm_duplicate=body.confirm_duplicate, commit=False
    )
    diff_before, diff_after = audit.changed(before, audit.snapshot(row, ("status", "void_reason")))
    entry = await audit.record_for_actor(
        db,
        actor,
        "review.restore",
        entity_type="transaction",
        entity_id=row.id,
        before=diff_before,
        after={**diff_after, "confirm_duplicate": body.confirm_duplicate},
    )
    return ReviewResolved(kind=body.kind, action="restore", id=row.id, status=row.status, audit_id=entry.id)


async def _transaction_action(
    db: AsyncSession, actor: Actor, item_id: str, body: ReviewResolve
) -> ReviewResolved:
    if body.action == "restore":
        return await _restore(db, actor, item_id, body)
    if body.kind != "transaction":
        raise Invalid(f"{body.action} does not apply to a {body.kind.replace('_', ' ')}")
    if body.action == "dismiss":
        row = await review.dismiss_flag(db, actor, item_id, commit=False)  # audits itself
        return ReviewResolved(kind=body.kind, action="dismiss", id=row.id, status=row.status)
    if body.action == "move_to_booked":
        row, target = await review.move_to_booked(db, actor, item_id, commit=False)  # audits itself
        return ReviewResolved(
            kind=body.kind, action="move_to_booked", id=row.id, status=row.status, related_ids=[target.id]
        )
    first, second = await review.swap_match(db, actor.user_id, item_id, body.with_id, commit=False)
    entry = await audit.record_for_actor(
        db,
        actor,
        "review.swap_match",
        entity_type="transaction",
        entity_id=first.id,
        after={"swapped_with": second.id},
    )
    return ReviewResolved(
        kind=body.kind,
        action="swap_match",
        id=first.id,
        status=first.status,
        related_ids=[second.id],
        audit_id=entry.id,
    )


async def _notification_action(
    db: AsyncSession, actor: Actor, item_id: str, body: ReviewResolve
) -> ReviewResolved:
    if body.action not in _NOTIFICATION_ACTIONS:
        raise Invalid(f"{body.action} does not apply to a notification")
    note = await get_owned(db, Notification, actor.user_id, item_id)
    before = {"status": note.status}
    if body.action == "assign_account":
        if body.account_id is None:
            raise Invalid("assign_account needs an account_id")
        note = await live.assign_account(db, actor.user_id, item_id, body.account_id, commit=False)
    else:
        note = await live.dismiss(db, actor.user_id, item_id, commit=False)
    entry = await audit.record_for_actor(
        db,
        actor,
        f"review.{body.action}",
        entity_type="notification",
        entity_id=note.id,
        before=before,
        after={"status": note.status, "account_id": body.account_id, "transaction_id": note.transaction_id},
    )
    related = [note.transaction_id] if note.transaction_id else []
    return ReviewResolved(
        kind=body.kind,
        action=body.action,
        id=note.id,
        status=note.status,
        related_ids=related,
        audit_id=entry.id,
    )


async def resolve(db: AsyncSession, actor: Actor, item_id: str, body: ReviewResolve) -> ReviewResolved:
    if body.kind == "notification":
        return await _notification_action(db, actor, item_id, body)
    if body.action not in _TRANSACTION_ACTIONS:
        raise Invalid(f"{body.action} does not apply to a {body.kind.replace('_', ' ')}")
    return await _transaction_action(db, actor, item_id, body)
