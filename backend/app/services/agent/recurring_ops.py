"""Agent writes on recurring payments (track, change, stop) with their audit rows and undo entries.

Like the other agent writes nothing commits here. The rows are made by the services the dashboard
uses (`recurring_service`, `recurring_detection`). The dashboard deletes a recurring payment for good,
so `stop` does too; undo recreates it (same id) while its category, account and merchant still exist.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Conflict, NotFound
from app.models.categorization import Category
from app.models.planning import RecurringExpense
from app.schemas.agent import (
    AgentRecurringCreate,
    AgentRecurringDetected,
    AgentRecurringUpdate,
    RecurringWrite,
)
from app.schemas.finance import RecurringExpenseCreate, RecurringExpenseResponse, RecurringExpenseUpdate
from app.services import audit, recurring_detection, recurring_service
from app.services.actor import Actor
from app.services.agent import undo
from app.services.ownership import get_owned

FIELDS = undo.RECURRING_FIELDS
_CONFIDENCE = ((6, "high"), (4, "medium"), (0, "low"))


def _confidence(occurrences: int) -> str:
    return next(label for floor, label in _CONFIDENCE if occurrences >= floor)


async def detected(db: AsyncSession, user_id: str) -> list[AgentRecurringDetected]:
    found = await recurring_detection.detect_recurring_expenses(db, user_id)
    return [
        AgentRecurringDetected(
            merchant=s.merchant,
            amount=s.amount,
            currency=s.currency,
            frequency=s.frequency,
            last_date=s.last_date,
            next_due_date=s.next_due_date,
            occurrences=s.occurrences,
            confidence=_confidence(s.occurrences),
        )
        for s in found
    ]


async def _view(db: AsyncSession, user_id: str, rec: RecurringExpense) -> RecurringExpenseResponse:
    out = RecurringExpenseResponse.model_validate(rec)
    if rec.category_id is not None:
        category = await db.get(Category, rec.category_id)
        out.category_name = category.name if category is not None and category.user_id == user_id else None
    return out


async def _written(
    db: AsyncSession, actor: Actor, rec: RecurringExpense, action: str, steps: list[dict[str, Any]]
) -> RecurringWrite:
    out = await _view(db, actor.user_id, rec)
    return RecurringWrite(**out.model_dump(), undo_token=await undo.record(db, actor, action, steps))


async def create(db: AsyncSession, actor: Actor, body: AgentRecurringCreate) -> RecurringWrite:
    values: dict[str, Any] = {}
    if body.from_detected is not None:
        wanted = recurring_detection.normalize_merchant(body.from_detected)
        match = next(
            (
                s
                for s in await recurring_detection.detect_recurring_expenses(db, actor.user_id)
                if recurring_detection.normalize_merchant(s.merchant) == wanted
            ),
            None,
        )
        if match is None:
            raise NotFound("No detected recurring payment for that merchant (see GET /recurring/detected)")
        values = {
            "name": match.merchant,
            "amount": match.amount,
            "currency": match.currency,
            "frequency": match.frequency,
            "next_due_date": match.next_due_date,
        }
    values.update(body.model_dump(exclude_unset=True, exclude={"from_detected"}))
    create_body = RecurringExpenseCreate(**values)
    twin = (
        await db.execute(
            select(RecurringExpense)
            .where(
                RecurringExpense.user_id == actor.user_id,
                func.lower(RecurringExpense.name) == create_body.name.strip().lower(),
            )
            .order_by(RecurringExpense.id)
            .limit(1)
        )
    ).scalar_one_or_none()
    if twin is not None:
        raise Conflict(f"'{twin.name}' is already tracked (id {twin.id}). Change that one instead.")
    rec = await recurring_service.add_recurring(db, actor.user_id, create_body)
    await db.refresh(rec)
    state = undo.state_of(undo.RECURRING, rec)
    await audit.record_for_actor(
        db, actor, "recurring.create", entity_type="recurring_expense", entity_id=rec.id, after=state
    )
    return await _written(
        db, actor, rec, "recurring.create", [undo.entry(undo.RECURRING, rec.id, None, state)]
    )


async def update(
    db: AsyncSession, actor: Actor, recurring_id: str, body: AgentRecurringUpdate
) -> RecurringWrite:
    current = await get_owned(db, RecurringExpense, actor.user_id, recurring_id)
    before = undo.state_of(undo.RECURRING, current)
    rec = await recurring_service.change_recurring(
        db, actor.user_id, recurring_id, RecurringExpenseUpdate(**body.model_dump(exclude_unset=True))
    )
    await db.refresh(rec)
    after = undo.state_of(undo.RECURRING, rec)
    diff_before, diff_after = audit.changed(before, after)
    steps = []
    if diff_after:
        await audit.record_for_actor(
            db,
            actor,
            "recurring.update",
            entity_type="recurring_expense",
            entity_id=rec.id,
            before=diff_before,
            after=diff_after,
        )
        steps = [undo.changed_entry(undo.RECURRING, rec.id, before, after)]
    return await _written(db, actor, rec, "recurring.update", steps)


async def delete(db: AsyncSession, actor: Actor, recurring_id: str) -> RecurringWrite:
    rec = await get_owned(db, RecurringExpense, actor.user_id, recurring_id)
    before = undo.state_of(undo.RECURRING, rec)
    out = await _view(db, actor.user_id, rec)
    await recurring_service.remove_recurring(db, actor.user_id, recurring_id)
    await audit.record_for_actor(
        db, actor, "recurring.delete", entity_type="recurring_expense", entity_id=recurring_id, before=before
    )
    token = await undo.record(
        db, actor, "recurring.delete", [undo.entry(undo.RECURRING, recurring_id, before, undo.DELETED)]
    )
    return RecurringWrite(**out.model_dump(), undo_token=token)
