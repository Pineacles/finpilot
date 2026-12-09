from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import get_current_user
from app.core.database import get_db
from app.models.user import User
from app.schemas.finance import (
    BudgetBulkCreate,
    BudgetBulkDelete,
    BudgetCreate,
    BudgetMove,
    BudgetResponse,
    BudgetUpdate,
    CashFlowMonth,
    MilestoneCreate,
    MilestoneResponse,
    RecurringExpenseCreate,
    RecurringExpenseResponse,
    RecurringExpenseUpdate,
    RecurringSuggestionResponse,
    SavingsGoalCreate,
    SavingsGoalResponse,
    SavingsGoalUpdate,
)
from app.services import budget_service, goals, recurring_detection, recurring_service
from app.services import stats as stats_service
from app.services.budget_service import BudgetNotFoundError
from app.services.recurring_service import RecurringNotFoundError

router = APIRouter(prefix="/api/dashboard", tags=["finance"])


# ─── Budgets ───────────────────────────────────────────────
# Logic lives in app.services.budget_service so the dashboard and the agent API stay in sync.


@router.get("/budgets", response_model=list[BudgetResponse])
async def list_budgets(
    month: str | None = Query(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$", description="YYYY-MM"),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Budgets with their spending. `month=YYYY-MM` measures that month (a past month ends where it
    ended); without it the running period."""
    first = date.fromisoformat(f"{month}-01") if month else None
    return await budget_service.list_budgets(db, user.id, first)


@router.post("/budgets", response_model=BudgetResponse)
async def create_budget(
    body: BudgetCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await budget_service.create_budget(db, user.id, body)


@router.post("/budgets/bulk", response_model=list[BudgetResponse])
async def create_budgets(
    body: BudgetBulkCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Create several budgets in one request, all or none."""
    return await budget_service.create_budgets(db, user.id, body)


@router.post("/budgets/bulk-delete")
async def delete_budgets(
    body: BudgetBulkDelete,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Delete several budgets in one request: the Undo of a bulk create."""
    return {"status": "deleted", "deleted": await budget_service.delete_budgets(db, user.id, body.ids)}


@router.post("/budgets/move", response_model=list[BudgetResponse])
async def move_budget(
    body: BudgetMove,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Move part of one budget to another in one transaction. Answers with both budgets, the one
    that gave first."""
    try:
        return await budget_service.move_budget(db, user.id, body)
    except BudgetNotFoundError:
        raise HTTPException(status_code=404, detail="Budget not found")


@router.patch("/budgets/{budget_id}", response_model=BudgetResponse)
async def update_budget(
    budget_id: str,
    body: BudgetUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Change a budget (name, amount, category, period, end date); what is left out stays."""
    try:
        return await budget_service.update_budget(db, user.id, budget_id, body)
    except BudgetNotFoundError:
        raise HTTPException(status_code=404, detail="Budget not found")


@router.delete("/budgets/{budget_id}")
async def delete_budget(
    budget_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        await budget_service.delete_budget(db, user.id, budget_id)
    except BudgetNotFoundError:
        raise HTTPException(status_code=404, detail="Budget not found")
    return {"status": "deleted"}


# ─── Savings Goals ─────────────────────────────────────────


@router.get("/goals", response_model=list[SavingsGoalResponse])
async def list_goals(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await goals.list_goals(db, user.id)


@router.post("/goals", response_model=SavingsGoalResponse)
async def create_goal(
    body: SavingsGoalCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await goals.create_goal(db, user.id, body)


@router.patch("/goals/{goal_id}", response_model=SavingsGoalResponse)
async def update_goal(
    goal_id: str,
    body: SavingsGoalUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        return await goals.update_goal(db, user.id, goal_id, body)
    except goals.GoalNotFoundError:
        raise HTTPException(status_code=404, detail="Goal not found")


# ─── Milestones ────────────────────────────────────────────


@router.get("/milestones", response_model=list[MilestoneResponse])
async def list_milestones(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await goals.list_milestones(db, user.id)


@router.post("/milestones", response_model=MilestoneResponse)
async def create_milestone(
    body: MilestoneCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await goals.create_milestone(db, user.id, body)


@router.patch("/milestones/{milestone_id}", response_model=MilestoneResponse)
async def update_milestone(
    milestone_id: str,
    achieved: bool = False,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        return await goals.achieve_milestone(db, user.id, milestone_id, achieved)
    except goals.MilestoneNotFoundError:
        raise HTTPException(status_code=404, detail="Milestone not found")


# ─── Recurring Expenses ───────────────────────────────────
# Note: /recurring/detected must be declared before /recurring/{recurring_id}
# so FastAPI doesn't swallow it as a path-param match.


@router.get("/recurring/detected", response_model=list[RecurringSuggestionResponse])
async def get_detected_recurring(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Suggested recurring expenses inferred from transaction history:
    merchants with >=3 similarly-timed, similarly-priced transactions that
    aren't already tracked as a RecurringExpense. Accept a suggestion by
    POSTing it to /recurring; dismissals are tracked client-side via
    /api/settings (dismissed_recurring_suggestions)."""
    suggestions = await recurring_detection.detect_recurring_expenses(db, user.id)
    return [RecurringSuggestionResponse(**vars(s)) for s in suggestions]


@router.get("/recurring", response_model=list[RecurringExpenseResponse])
async def list_recurring(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await recurring_service.list_recurring(db, user.id)


@router.post("/recurring", response_model=RecurringExpenseResponse)
async def create_recurring(
    body: RecurringExpenseCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await recurring_service.create_recurring(db, user.id, body)


@router.patch("/recurring/{recurring_id}", response_model=RecurringExpenseResponse)
async def update_recurring(
    recurring_id: str,
    body: RecurringExpenseUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        return await recurring_service.update_recurring(db, user.id, recurring_id, body)
    except RecurringNotFoundError:
        raise HTTPException(status_code=404, detail="Recurring expense not found")


@router.delete("/recurring/{recurring_id}")
async def delete_recurring(
    recurring_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        await recurring_service.delete_recurring(db, user.id, recurring_id)
    except RecurringNotFoundError:
        raise HTTPException(status_code=404, detail="Recurring expense not found")
    return {"status": "deleted", "id": recurring_id}


# ─── Cash Flow ─────────────────────────────────────────────


@router.get("/cashflow", response_model=list[CashFlowMonth])
async def get_cashflow(
    months: int = Query(default=6, ge=1, le=120),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await stats_service.cashflow(db, user.id, months)
