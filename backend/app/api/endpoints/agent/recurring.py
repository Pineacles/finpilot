"""Agent API: detect, track, change and stop recurring payments (the list is in `planning`)."""

from fastapi import APIRouter, status

from app.api.endpoints.agent._common import Db, Paging, Read, Write
from app.schemas.agent import (
    AgentRecurringCreate,
    AgentRecurringDetected,
    AgentRecurringUpdate,
    Page,
    RecurringWrite,
)
from app.services.agent import recurring_ops
from app.services.agent.idempotency import run_once
from app.services.agent.paging import slice_page

router = APIRouter(tags=["agent-recurring"])


@router.get(
    "/recurring/detected",
    response_model=Page[AgentRecurringDetected],
    summary="Recurring payments the dashboard detects but nobody tracks",
)
async def detected_recurring(ctx: Read, db: Db, page: Paging) -> Page[AgentRecurringDetected]:
    """What the dashboard proposes: receivers with at least three payments at a regular interval
    (weekly, monthly or yearly) and similar amounts that are not tracked yet, by next date. `amount` is the
    average, `next_due_date` the last date plus one period, `confidence` follows the number of payments
    (3 low, 4 or 5 medium, 6 or more high). Track one with `POST /recurring` and `from_detected`."""
    return slice_page(await recurring_ops.detected(db, ctx.user_id), page.limit, page.offset)


@router.post(
    "/recurring",
    response_model=RecurringWrite,
    status_code=status.HTTP_201_CREATED,
    summary="Track a recurring payment",
)
async def track_recurring(body: AgentRecurringCreate, ctx: Write, db: Db) -> dict[str, object]:
    """Track a bill or subscription: give `name`, `amount` and `next_due_date` (and `frequency`, `currency`,
    `category_id`), or name a detected candidate with `from_detected` (its merchant) to take the rest from it.
    A name that is tracked already (any case) is 409 with the existing id. Audited; returns an `undo_token`
    (see `POST /undo`, which removes it again while it is as created); honours `Idempotency-Key`."""
    return await run_once(db, ctx, ctx.fingerprint(body), lambda: recurring_ops.create(db, ctx.actor, body))


@router.patch(
    "/recurring/{recurring_id}", response_model=RecurringWrite, summary="Change a recurring payment"
)
async def update_recurring(
    recurring_id: str, body: AgentRecurringUpdate, ctx: Write, db: Db
) -> dict[str, object]:
    """Change the amount, frequency, next due date, name or category, or switch it off with `active=false`
    (and back on). Audited; returns an `undo_token` that puts the old values back while nothing changed them since;
    honours `Idempotency-Key`."""
    return await run_once(
        db,
        ctx,
        ctx.fingerprint({"id": recurring_id, **body.model_dump(mode="json", exclude_unset=True)}),
        lambda: recurring_ops.update(db, ctx.actor, recurring_id, body),
    )


@router.delete(
    "/recurring/{recurring_id}", response_model=RecurringWrite, summary="Stop tracking a recurring payment"
)
async def stop_recurring(recurring_id: str, ctx: Write, db: Db) -> dict[str, object]:
    """Remove it from the tracked list, as the dashboard does (the payments themselves stay). The answer
    shows it as it was; the `undo_token` recreates it (same id) while its category, account and merchant exist.
    To pause it instead, `PATCH` with `active=false`. Audited; honours `Idempotency-Key`."""
    return await run_once(
        db,
        ctx,
        ctx.fingerprint({"id": recurring_id}),
        lambda: recurring_ops.delete(db, ctx.actor, recurring_id),
    )
