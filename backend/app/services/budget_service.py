"""Budget CRUD + status: shared between the dashboard router
(api/endpoints/finance.py) and the agent API (api/endpoints/agent/planning.py)
so "spent/remaining/pct_used" is computed identically on both surfaces.
"""

from __future__ import annotations

from datetime import date, timedelta

from dateutil.relativedelta import relativedelta
from sqlalchemy import and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Unprocessable
from app.core.money import ZERO, quantize_to, to_decimal
from app.models.categorization import Category
from app.models.ledger import Transaction, TransactionSplit
from app.models.planning import Budget
from app.schemas.finance import BudgetBulkCreate, BudgetCreate, BudgetMove, BudgetResponse, BudgetUpdate
from app.services.ownership import check_owned
from app.services.stats import (
    SPLIT_JOIN,
    counts_in_flow,
    is_spending_line,
    line_category_id,
    line_spend,
)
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


def reference_day(month: date | None, today: date) -> date:
    """The day whose period a budget is measured over: today for the running month (or no month
    asked), the last day of any other month, so a past month shows what that month ended at."""
    if month is None or (month.year, month.month) == (today.year, today.month):
        return today
    first = month.replace(day=1)
    return (first + relativedelta(months=1)) - timedelta(days=1)


async def list_budgets(db: AsyncSession, user_id: str, month: date | None = None) -> list[BudgetResponse]:
    """Every budget with what was spent in its period. `month` (any day of it) measures the periods of
    that month instead of the running one; without it, today's."""
    result = await db.execute(
        select(Budget, Category)
        .outerjoin(Category, Budget.category_id == Category.id)
        .where(Budget.user_id == user_id)
        .order_by(Budget.name, Budget.id)
    )

    responses = []
    today = reference_day(month, await user_today(db, user_id))
    for budget, cat in result.all():
        period_start, period_end = get_period_range(budget.period, today)

        spent_query = (
            select(
                func.coalesce(func.sum(line_spend()), 0),
                func.count(func.distinct(Transaction.id)),
                func.count(func.distinct(Transaction.date)),
            )
            .select_from(Transaction)
            .outerjoin(TransactionSplit, SPLIT_JOIN)
            .where(
                and_(
                    Transaction.user_id == user_id,
                    counts_in_flow(lines=True),
                    Transaction.date >= period_start,
                    Transaction.date <= period_end,
                    is_spending_line(),
                )
            )
        )
        if budget.category_id:
            spent_query = spent_query.where(line_category_id() == budget.category_id)

        total, payment_count, payment_days = (await db.execute(spent_query)).one()
        spent = to_decimal(total)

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
                payment_count=payment_count,
                payment_days=payment_days,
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


async def create_budgets(db: AsyncSession, user_id: str, body: BudgetBulkCreate) -> list[BudgetResponse]:
    """Create every budget in `body` in one transaction (one commit): a category that is not the
    caller's fails the whole request and nothing is saved. Answers in the order given."""
    for category_id in {b.category_id for b in body.budgets}:
        await check_owned(db, Category, user_id, category_id)
    rows = [Budget(user_id=user_id, **b.model_dump()) for b in body.budgets]
    db.add_all(rows)
    await db.commit()
    return [
        BudgetResponse(
            id=r.id,
            name=r.name,
            category_id=r.category_id,
            amount=r.amount,
            period=r.period,
            start_date=r.start_date,
            end_date=r.end_date,
            spent=ZERO,
            remaining=r.amount,
            pct_used=ZERO,
        )
        for r in rows
    ]


async def delete_budgets(db: AsyncSession, user_id: str, ids: list[str]) -> int:
    """Delete the caller's budgets with these ids in one commit (the Undo of a bulk create); ids that
    are not theirs, or gone already, are skipped. Returns how many went."""
    rows = (
        (await db.execute(select(Budget).where(Budget.user_id == user_id, Budget.id.in_(ids))))
        .scalars()
        .all()
    )
    for row in rows:
        await db.delete(row)
    await db.commit()
    return len(rows)


async def delete_budget(db: AsyncSession, user_id: str, budget_id: str) -> None:
    result = await db.execute(select(Budget).where(and_(Budget.id == budget_id, Budget.user_id == user_id)))
    budget = result.scalar_one_or_none()
    if not budget:
        raise BudgetNotFoundError(budget_id)
    await db.delete(budget)
    await db.commit()


async def update_budget(db: AsyncSession, user_id: str, budget_id: str, body: BudgetUpdate) -> BudgetResponse:
    """Change a budget's name, amount, category, period or end date; what the body leaves out stays.
    A `category_id` of null (sent explicitly) makes it an overall budget."""
    result = await db.execute(select(Budget).where(and_(Budget.id == budget_id, Budget.user_id == user_id)))
    budget = result.scalar_one_or_none()
    if not budget:
        raise BudgetNotFoundError(budget_id)
    changes = body.model_dump(exclude_unset=True)
    for required in ("name", "amount", "period"):
        if required in changes and changes[required] is None:
            del changes[required]  # not nullable: a null means "leave it"
    if "category_id" in changes:
        await check_owned(db, Category, user_id, changes["category_id"])
    for field, value in changes.items():
        setattr(budget, field, value)
    await db.commit()
    return next(b for b in await list_budgets(db, user_id) if b.id == budget_id)


async def move_budget(db: AsyncSession, user_id: str, body: BudgetMove) -> list[BudgetResponse]:
    """Take `amount` from one budget and give it to another in one transaction: both change or
    neither does. The rows are locked in id order, so two moves cannot deadlock or lose an update.
    Returns the two budgets (source first), measured for `month` when given."""
    if body.from_id == body.to_id:
        raise Unprocessable("Choose two different budgets")
    rows = (
        (
            await db.execute(
                select(Budget)
                .where(Budget.user_id == user_id, Budget.id.in_([body.from_id, body.to_id]))
                .order_by(Budget.id)
                .with_for_update()
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )
    found = {b.id: b for b in rows}
    for budget_id in (body.from_id, body.to_id):
        if budget_id not in found:
            raise BudgetNotFoundError(budget_id)
    source, target = found[body.from_id], found[body.to_id]
    if source.amount < body.amount:
        raise Unprocessable(f"The budget {source.name} has only {source.amount} to give")
    source.amount -= body.amount
    target.amount += body.amount
    await db.commit()
    first = date.fromisoformat(f"{body.month}-01") if body.month else None
    listed = {b.id: b for b in await list_budgets(db, user_id, first)}
    return [listed[body.from_id], listed[body.to_id]]
