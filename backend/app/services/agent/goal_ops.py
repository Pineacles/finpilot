"""Agent writes on savings goals and milestones, with their audit rows and undo entries.

Nothing commits here. The rows are made by `services.goals`, the dashboard's. The dashboard has no
delete for either and no monthly contribution or account link on a goal that it uses, so neither exists here.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Conflict
from app.models.planning import Milestone, SavingsGoal
from app.schemas.agent import (
    AgentGoalCreate,
    AgentGoalUpdate,
    AgentMilestoneCreate,
    GoalWrite,
    MilestoneWrite,
)
from app.schemas.finance import MilestoneCreate, MilestoneResponse, SavingsGoalCreate, SavingsGoalUpdate
from app.services import audit, goals
from app.services.actor import Actor
from app.services.agent import undo
from app.services.ownership import get_owned
from app.services.portfolio.positions import compute_total_wealth
from app.services.user_time import get_base_currency


async def _goal_written(
    db: AsyncSession, actor: Actor, goal: SavingsGoal, action: str, steps: list[dict[str, Any]]
) -> GoalWrite:
    out = goals.goal_response(goal, await compute_total_wealth(db, actor.user_id))
    return GoalWrite(**out.model_dump(), undo_token=await undo.record(db, actor, action, steps))


async def create_goal(db: AsyncSession, actor: Actor, body: AgentGoalCreate) -> GoalWrite:
    values = body.model_dump(exclude_unset=True)
    goal = await goals.add_goal(db, actor.user_id, SavingsGoalCreate(**values))
    await db.refresh(goal)
    state = undo.state_of(undo.GOAL, goal)
    await audit.record_for_actor(
        db, actor, "goal.create", entity_type="savings_goal", entity_id=goal.id, after=state
    )
    return await _goal_written(db, actor, goal, "goal.create", [undo.entry(undo.GOAL, goal.id, None, state)])


async def update_goal(db: AsyncSession, actor: Actor, goal_id: str, body: AgentGoalUpdate) -> GoalWrite:
    current = await get_owned(db, SavingsGoal, actor.user_id, goal_id)
    before = undo.state_of(undo.GOAL, current)
    goal = await goals.change_goal(
        db, actor.user_id, goal_id, SavingsGoalUpdate(**body.model_dump(exclude_unset=True))
    )
    await db.refresh(goal)
    after = undo.state_of(undo.GOAL, goal)
    diff_before, diff_after = audit.changed(before, after)
    steps = []
    if diff_after:
        await audit.record_for_actor(
            db,
            actor,
            "goal.update",
            entity_type="savings_goal",
            entity_id=goal.id,
            before=diff_before,
            after=diff_after,
        )
        steps = [undo.changed_entry(undo.GOAL, goal.id, before, after)]
    return await _goal_written(db, actor, goal, "goal.update", steps)


async def _milestone_written(
    db: AsyncSession, actor: Actor, ms: Milestone, action: str, steps: list[dict[str, Any]]
) -> MilestoneWrite:
    out = MilestoneResponse.model_validate(ms).model_dump()
    currency = await get_base_currency(db, actor.user_id)
    return MilestoneWrite(**out, currency=currency, undo_token=await undo.record(db, actor, action, steps))


async def create_milestone(db: AsyncSession, actor: Actor, body: AgentMilestoneCreate) -> MilestoneWrite:
    ms = await goals.add_milestone(db, actor.user_id, MilestoneCreate(**body.model_dump()))
    await db.refresh(ms)
    state = undo.state_of(undo.MILESTONE, ms)
    await audit.record_for_actor(
        db, actor, "milestone.create", entity_type="milestone", entity_id=ms.id, after=state
    )
    return await _milestone_written(
        db, actor, ms, "milestone.create", [undo.entry(undo.MILESTONE, ms.id, None, state)]
    )


async def achieve_milestone(db: AsyncSession, actor: Actor, milestone_id: str) -> MilestoneWrite:
    current = await get_owned(db, Milestone, actor.user_id, milestone_id)
    if current.achieved:
        raise Conflict("This milestone is already marked achieved.")
    before = undo.state_of(undo.MILESTONE, current)
    ms = await goals.mark_achieved(db, actor.user_id, milestone_id)
    await db.refresh(ms)
    after = undo.state_of(undo.MILESTONE, ms)
    diff_before, diff_after = audit.changed(before, after)
    await audit.record_for_actor(
        db,
        actor,
        "milestone.achieve",
        entity_type="milestone",
        entity_id=ms.id,
        before=diff_before,
        after=diff_after,
    )
    return await _milestone_written(
        db, actor, ms, "milestone.achieve", [undo.changed_entry(undo.MILESTONE, ms.id, before, after)]
    )
