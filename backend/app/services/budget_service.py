"""Budget CRUD + status: shared between the dashboard router
(api/endpoints/finance.py) and the agent API (api/endpoints/agent/planning.py)
so "spent/remaining/pct_used" is computed identically on both surfaces.
"""

from __future__ import annotations

from datetime import date, timedelta

from dateutil.relativedelta import relativedelta
from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.money import ZERO, quantize_to, to_decimal
from app.models.categorization import Category
from app.models.ledger import Transaction
from app.models.planning import Budget
from app.schemas.finance import BudgetCreate, BudgetResponse
from app.services.ownership import check_owned
from app.services.stats import counts_in_flow, is_spending_row, spend_amount
from app.services.user_time import user_today


class BudgetNotFoundError(Exception):
    def __init__(self, budget_id: str):
        self.budget_id = budget_id
        super().__init__(f"Budget not found: {budget_id}")


def get_period_range(period: str, ref_date: date) -> tuple[date, date]:
    if period == "weekly":
        start = ref_date - timedelta(days=ref_date.weekday())
        end = start + timedelta(days=6)
    elif period == "yearly":
        start = ref_date.replace(month=1, day=1)
        end = ref_date.replace(month=12, day=31)
    else:  # monthly
        start = ref_date.replace(day=1)
        end = (start + relativedelta(months=1)) - timedelta(days=1)
    return start, end


async def list_budgets(db: AsyncSession, user_id: str) -> list[BudgetResponse]:
    result = await db.execute(
        select(Budget, Category)
        .outerjoin(Category, Budget.category_id == Category.id)
        .where(Budget.user_id == user_id)
        .order_by(Budget.name, Budget.id)
    )

    responses = []
    today = await user_today(db, user_id)
    for budget, cat in result.all():
        period_start, period_end = get_period_range(budget.period, today)

        spent_query = select(func.coalesce(func.sum(spend_amount()), 0)).where(
            and_(
                Transaction.user_id == user_id,
                counts_in_flow(),
                Transaction.date >= period_start,
                Transaction.date <= period_end,
                is_spending_row(),
            )
        )
        if budget.category_id:
            spent_query = spent_query.where(Transaction.category_id == budget.category_id)

        spent_result = await db.execute(spent_query)
        spent = to_decimal(spent_result.scalar())

        responses.append(
            BudgetResponse(
                id=budget.id,
                name=budget.name,
                category_id=budget.category_id,
                category_name=cat.name if cat else None,
                amount=budget.amount,
                period=budget.period,
                start_date=budget.start_date,
                end_date=budget.end_date,
                spent=spent,
                remaining=max(budget.amount - spent, ZERO),
                pct_used=quantize_to(spent / budget.amount * 100, "0.01") if budget.amount else ZERO,
            )
        )
    return responses


async def currency_map(db: AsyncSession, user_id: str) -> dict[str, str]:
    """Budget id -> currency (the dashboard's response has no currency field)."""
    rows = await db.execute(select(Budget.id, Budget.currency).where(Budget.user_id == user_id))
    return {budget_id: currency for budget_id, currency in rows.all()}


async def create_budget(db: AsyncSession, user_id: str, body: BudgetCreate) -> BudgetResponse:
    await check_owned(db, Category, user_id, body.category_id)
    budget = Budget(user_id=user_id, **body.model_dump())
    db.add(budget)
    await db.commit()
    await db.refresh(budget)
    return BudgetResponse(
        id=budget.id,
        name=budget.name,
        category_id=budget.category_id,
        amount=budget.amount,
        period=budget.period,
        start_date=budget.start_date,
        end_date=budget.end_date,
        spent=ZERO,
        remaining=budget.amount,
        pct_used=ZERO,
    )


async def delete_budget(db: AsyncSession, user_id: str, budget_id: str) -> None:
    result = await db.execute(select(Budget).where(and_(Budget.id == budget_id, Budget.user_id == user_id)))
    budget = result.scalar_one_or_none()
    if not budget:
        raise BudgetNotFoundError(budget_id)
    await db.delete(budget)
    await db.commit()
