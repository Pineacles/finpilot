"""The owner's usual month, from real data: what comes in as salary, what goes out, what sits in cash.

Shared by the loan scenario and the cash reserve. Averages cover the last six complete calendar
months; a month with no booked activity at all does not drag the average down.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.money import ZERO, quantize_to, to_decimal
from app.models.categorization import Category
from app.models.enums import TransactionStatus
from app.models.ledger import Transaction, TransactionSplit
from app.services import accounts as account_service
from app.services import stats
from app.services.user_time import user_today

WINDOW_MONTHS = 6


@dataclass(frozen=True, slots=True)
class Baseline:
    net_salary: Decimal  # average per month
    spending: Decimal  # average per month
    cash: Decimal  # bank accounts today
    months: int  # months with data that the averages cover


def window(today: date, months: int = WINDOW_MONTHS) -> tuple[date, date]:
    """First and last day of the last `months` complete calendar months."""
    end = today.replace(day=1) - timedelta(days=1)
    y, m = end.year, end.month - (months - 1)
    while m < 1:
        m += 12
        y -= 1
    return date(y, m, 1), end


async def _active_months(db: AsyncSession, user_id: str, start: date, end: date) -> int:
    month = func.date_trunc("month", Transaction.date)
    rows = await db.execute(
        select(func.count(func.distinct(month))).where(
            Transaction.user_id == user_id,
            Transaction.date >= start,
            Transaction.date <= end,
            Transaction.status != TransactionStatus.VOID.value,
            stats.counts_in_flow(),
        )
    )
    return int(rows.scalar() or 0)


async def salary_between(db: AsyncSession, user_id: str, start: date, end: date) -> Decimal:
    """Money in on lines categorised as Salary."""
    total = (
        await db.execute(
            select(func.coalesce(func.sum(stats.line_income()), 0))
            .select_from(Transaction)
            .outerjoin(TransactionSplit, stats.SPLIT_JOIN)
            .join(Category, Category.id == stats.line_category_id())
            .where(
                Transaction.user_id == user_id,
                Category.user_id == user_id,
                Category.name == "Salary",
                stats.counts_in_flow(lines=True),
                Transaction.date >= start,
                Transaction.date <= end,
            )
        )
    ).scalar()
    return to_decimal(total)


async def bank_cash(db: AsyncSession, user_id: str) -> Decimal:
    total = ZERO
    for acct in await account_service.get_accounts(db, user_id):
        if acct.kind == "bank":
            total += await account_service.compute_account_balance(db, user_id, acct)
    return quantize_to(total, "0.01")


async def compute(db: AsyncSession, user_id: str) -> Baseline:
    today = await user_today(db, user_id)
    start, end = window(today)
    months = max(await _active_months(db, user_id, start, end), 1)
    salary = await salary_between(db, user_id, start, end)
    spent = await stats.spent_between(db, user_id, start, end)
    return Baseline(
        net_salary=quantize_to(salary / months, "0.01"),
        spending=quantize_to(spent / months, "0.01"),
        cash=await bank_cash(db, user_id),
        months=months,
    )
