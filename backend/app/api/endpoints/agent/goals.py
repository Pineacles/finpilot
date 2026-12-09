"""Agent API: create and change savings goals, create and tick off milestones (the lists are in `planning`)."""

from fastapi import APIRouter, status

from app.api.endpoints.agent._common import Db, Write
from app.schemas.agent import (
    AgentGoalCreate,
    AgentGoalUpdate,
    AgentMilestoneCreate,
    GoalWrite,
    MilestoneWrite,
)
from app.services.agent import goal_ops
from app.services.agent.idempotency import run_once

router = APIRouter(tags=["agent-goals"])


@router.post(
    "/goals", response_model=GoalWrite, status_code=status.HTTP_201_CREATED, summary="Create a savings goal"
)
async def create_goal(body: AgentGoalCreate, ctx: Write, db: Db) -> dict[str, object]:
    """A goal with a `target_amount`, an optional `target_date` and a currency (the base currency when left
    out). Progress is measured against total wealth, like the dashboard. The goal has no account link or
    monthly contribution in the dashboard, so neither exists here. Audited; returns an `undo_token` that
    deletes it again while it is as created; honours `Idempotency-Key`."""
    return await run_once(db, ctx, ctx.fingerprint(body), lambda: goal_ops.create_goal(db, ctx.actor, body))


@router.patch("/goals/{goal_id}", response_model=GoalWrite, summary="Change a savings goal")
async def update_goal(goal_id: str, body: AgentGoalUpdate, ctx: Write, db: Db) -> dict[str, object]:
    """Change the name, the target amount or the target date (`null` removes the date). Audited; returns an
    `undo_token` that puts the old values back while nothing changed them since; honours `Idempotency-Key`."""
    return await run_once(
        db,
        ctx,
        ctx.fingerprint({"id": goal_id, **body.model_dump(mode="json", exclude_unset=True)}),
        lambda: goal_ops.update_goal(db, ctx.actor, goal_id, body),
    )


@router.post(
    "/milestones",
    response_model=MilestoneWrite,
    status_code=status.HTTP_201_CREATED,
    summary="Create a milestone",
)
async def create_milestone(body: AgentMilestoneCreate, ctx: Write, db: Db) -> dict[str, object]:
    """A milestone with an optional date and an optional net worth or savings target, in the base currency.
    Audited; returns an `undo_token` that deletes it again while it is as created; honours `Idempotency-Key`."""
    return await run_once(
        db, ctx, ctx.fingerprint(body), lambda: goal_ops.create_milestone(db, ctx.actor, body)
    )


@router.post(
    "/milestones/{milestone_id}/achieve", response_model=MilestoneWrite, summary="Mark a milestone achieved"
)
async def achieve_milestone(milestone_id: str, ctx: Write, db: Db) -> dict[str, object]:
    """Mark it achieved, as the dashboard does (409 when it is already). Audited; the `undo_token` makes it
    open again while nothing changed it since; honours `Idempotency-Key`."""
    return await run_once(
        db,
        ctx,
        ctx.fingerprint({"id": milestone_id}),
        lambda: goal_ops.achieve_milestone(db, ctx.actor, milestone_id),
    )
