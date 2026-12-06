"""Agent API: budgets, goals, milestones and recurring expenses (read), plus budget preview and apply (write)."""

from typing import Any

from fastapi import APIRouter

from app.api.endpoints.agent._common import Db, Paging, Read, Write
from app.schemas.agent import (
    AgentBudget,
    AgentMilestone,
    BudgetApplyRequest,
    BudgetApplyResult,
    BudgetPreview,
    BudgetPreviewRequest,
    Page,
)
from app.schemas.finance import MilestoneResponse, RecurringExpenseResponse, SavingsGoalResponse
from app.services import budget_service, goals, recurring_service
from app.services.agent import budgets as agent_budgets
from app.services.agent.idempotency import run_once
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


@router.post(
    "/budgets/preview", response_model=BudgetPreview, summary="Preview budget changes (writes nothing)"
)
async def preview_budgets(body: BudgetPreviewRequest, ctx: Write, db: Db) -> BudgetPreview:
    """The diff a list of budget changes would make, computed by the server and stored nowhere. Up to
    60 lines; each names its budget by `budget_id`, `category_id`, `category` (name) or `overall`, and
    is `set` (amount per period; creates the budget when none exists, otherwise changes it) or
    `delete`. Per line: before and after; plus the monthly total of all budgets per currency before
    and after, and the line errors. `diff_hash` (null with errors) goes unchanged to `/budgets/apply`.
    Show the diff to the user and apply only after an explicit yes."""
    return await agent_budgets.preview(db, ctx.user_id, body)


@router.post("/budgets/apply", response_model=BudgetApplyResult, summary="Apply previewed budget changes")
async def apply_budgets(body: BudgetApplyRequest, ctx: Write, db: Db) -> dict[str, Any]:
    """Write the changes of a preview, all or nothing, in one transaction. Needs the preview's
    `diff_hash`: it binds the user, the exact changes and the amounts they start from, so a changed
    request or a budget that moved since is refused (409, preview again); errors in the lines are 422.
    One audit row per change (the optional `note` is stored in it). The answer carries one
    `undo_token` for `POST /undo` (budgets created are removed, changed ones put back, deleted ones
    recreated, when not touched since). Honours `Idempotency-Key`."""
    return await run_once(db, ctx, ctx.fingerprint(body), lambda: agent_budgets.apply(db, ctx.actor, body))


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
