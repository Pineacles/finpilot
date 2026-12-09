"""Savings goals and milestones.

Progress of a savings goal is measured against real total wealth (portfolio + cash + bank balance,
`portfolio.positions.compute_total_wealth`), not against the manual `current_amount` column, so the
dashboard and the agent API show the same figure.
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import utcnow
from app.core.money import ZERO, quantize_to
from app.models.planning import Milestone, SavingsGoal
from app.schemas.finance import (
    MilestoneCreate,
    MilestoneResponse,
    SavingsGoalCreate,
    SavingsGoalResponse,
    SavingsGoalUpdate,
)
from app.services.portfolio.positions import compute_total_wealth


class GoalNotFoundError(Exception):
    pass


class MilestoneNotFoundError(Exception):
    pass


def goal_response(goal: SavingsGoal, total_wealth: Decimal) -> SavingsGoalResponse:
    """The response with progress computed from real total wealth. `current_amount` is overridden with
    the same figure so the "amount saved so far" a client displays stays consistent with `progress_pct`."""
    r = SavingsGoalResponse.model_validate(goal)
    r.current_amount = quantize_to(total_wealth, "0.01")
    r.progress_pct = (
        quantize_to(total_wealth / goal.target_amount * 100, "0.01") if goal.target_amount else ZERO
    )
    return r


async def list_goals(db: AsyncSession, user_id: str) -> list[SavingsGoalResponse]:
    result = await db.execute(select(SavingsGoal).where(SavingsGoal.user_id == user_id))
    goals = result.scalars().all()
    total_wealth = await compute_total_wealth(db, user_id)
    return [goal_response(g, total_wealth) for g in goals]


async def list_goals_page(
    db: AsyncSession, user_id: str, *, limit: int, offset: int
) -> tuple[list[SavingsGoalResponse], int]:
    """Goals in a stable order (creation, then id) with the total, for the agent API."""
    goals = (
        (
            await db.execute(
                select(SavingsGoal)
                .where(SavingsGoal.user_id == user_id)
                .order_by(SavingsGoal.created_at, SavingsGoal.id)
            )
        )
        .scalars()
        .all()
    )
    total_wealth = await compute_total_wealth(db, user_id)
    return [goal_response(g, total_wealth) for g in goals[offset : offset + limit]], len(goals)


async def add_goal(db: AsyncSession, user_id: str, body: SavingsGoalCreate) -> SavingsGoal:
    """Add the goal and flush; the caller commits."""
    goal = SavingsGoal(user_id=user_id, **body.model_dump())
    db.add(goal)
    await db.flush()
    return goal


async def create_goal(db: AsyncSession, user_id: str, body: SavingsGoalCreate) -> SavingsGoalResponse:
    goal = await add_goal(db, user_id, body)
    await db.commit()
    await db.refresh(goal)
    return goal_response(goal, await compute_total_wealth(db, user_id))


async def change_goal(db: AsyncSession, user_id: str, goal_id: str, body: SavingsGoalUpdate) -> SavingsGoal:
    """Apply the fields the body sets and flush; the caller commits."""
    goal = (
        await db.execute(select(SavingsGoal).where(SavingsGoal.id == goal_id, SavingsGoal.user_id == user_id))
    ).scalar_one_or_none()
    if goal is None:
        raise GoalNotFoundError(goal_id)
    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(goal, field, value)
    await db.flush()
    return goal


async def update_goal(
    db: AsyncSession, user_id: str, goal_id: str, body: SavingsGoalUpdate
) -> SavingsGoalResponse:
    goal = await change_goal(db, user_id, goal_id, body)
    await db.commit()
    await db.refresh(goal)
    return goal_response(goal, await compute_total_wealth(db, user_id))


async def list_milestones(db: AsyncSession, user_id: str) -> list[Milestone]:
    result = await db.execute(
        select(Milestone).where(Milestone.user_id == user_id).order_by(Milestone.target_date)
    )
    return list(result.scalars().all())


async def list_milestones_page(
    db: AsyncSession, user_id: str, *, limit: int, offset: int
) -> tuple[list[Milestone], int]:
    rows = (
        (
            await db.execute(
                select(Milestone)
                .where(Milestone.user_id == user_id)
                .order_by(Milestone.target_date.nulls_last(), Milestone.name, Milestone.id)
            )
        )
        .scalars()
        .all()
    )
    return list(rows[offset : offset + limit]), len(rows)


async def add_milestone(db: AsyncSession, user_id: str, body: MilestoneCreate) -> Milestone:
    """Add the milestone and flush; the caller commits."""
    ms = Milestone(user_id=user_id, **body.model_dump())
    db.add(ms)
    await db.flush()
    return ms


async def create_milestone(db: AsyncSession, user_id: str, body: MilestoneCreate) -> MilestoneResponse:
    ms = await add_milestone(db, user_id, body)
    await db.commit()
    await db.refresh(ms)
    return MilestoneResponse.model_validate(ms)


async def mark_achieved(db: AsyncSession, user_id: str, milestone_id: str) -> Milestone:
    """Mark the milestone achieved (as the dashboard does) and flush; the caller commits."""
    ms = (
        await db.execute(select(Milestone).where(Milestone.id == milestone_id, Milestone.user_id == user_id))
    ).scalar_one_or_none()
    if ms is None:
        raise MilestoneNotFoundError(milestone_id)
    ms.achieved = True
    ms.achieved_at = utcnow()
    await db.flush()
    return ms


async def achieve_milestone(
    db: AsyncSession, user_id: str, milestone_id: str, achieved: bool
) -> MilestoneResponse:
    if achieved:
        ms = await mark_achieved(db, user_id, milestone_id)
    else:
        found = (
            await db.execute(
                select(Milestone).where(Milestone.id == milestone_id, Milestone.user_id == user_id)
            )
        ).scalar_one_or_none()
        if found is None:
            raise MilestoneNotFoundError(milestone_id)
        ms = found
    await db.commit()
    await db.refresh(ms)
    return MilestoneResponse.model_validate(ms)
