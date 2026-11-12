"""Agent API: budgets, goals, milestones and recurring expenses (read only; the user plans in the dashboard)."""

from fastapi import APIRouter

from app.api.endpoints.agent._common import Db, Paging, Read
from app.schemas.agent import AgentBudget, AgentMilestone, Page
from app.schemas.finance import MilestoneResponse, RecurringExpenseResponse, SavingsGoalResponse
from app.services import budget_service, goals, recurring_service
from app.services.agent.paging import slice_page
from app.services.user_time import get_base_currency

router = APIRouter(tags=["agent-planning"])


@router.get("/budgets", response_model=Page[AgentBudget], summary="Budgets with spend status")
async def list_budgets(ctx: Read, db: Db, page: Paging) -> Page[AgentBudget]:
    """Budgets by name (then id) with `spent`, `remaining` and `pct_used` for the current period.
    Spending is the dashboard's: settlements, transfers and void rows never count."""
    currencies = await budget_service.currency_map(db, ctx.user_id)
    items = [
        AgentBudget(**b.model_dump(), currency=currencies[b.id])
        for b in await budget_service.list_budgets(db, ctx.user_id)
    ]
    return slice_page(items, page.limit, page.offset)


@router.get("/goals", response_model=Page[SavingsGoalResponse], summary="Savings goals with progress")
async def list_goals(ctx: Read, db: Db, page: Paging) -> Page[SavingsGoalResponse]:
    """Savings goals oldest first. Progress is measured against total wealth (portfolio, cash and
    bank balances), not the manual `current_amount`."""
    items, total = await goals.list_goals_page(db, ctx.user_id, limit=page.limit, offset=page.offset)
    return Page.of(items, total, page.limit, page.offset)


@router.get("/milestones", response_model=Page[AgentMilestone], summary="Milestones")
async def list_milestones(ctx: Read, db: Db, page: Paging) -> Page[AgentMilestone]:
    """Milestones by target date (undated last), then name, then id. Amounts are in `currency`, the
    user's base currency."""
    rows, total = await goals.list_milestones_page(db, ctx.user_id, limit=page.limit, offset=page.offset)
    currency = await get_base_currency(db, ctx.user_id)
    items = [
        AgentMilestone(**MilestoneResponse.model_validate(r).model_dump(), currency=currency) for r in rows
    ]
    return Page.of(items, total, page.limit, page.offset)


@router.get("/recurring", response_model=Page[RecurringExpenseResponse], summary="Tracked recurring expenses")
async def list_recurring(ctx: Read, db: Db, page: Paging) -> Page[RecurringExpenseResponse]:
    """Bills and subscriptions the user tracks, by next due date (then id)."""
    return slice_page(await recurring_service.list_recurring(db, ctx.user_id), page.limit, page.offset)
