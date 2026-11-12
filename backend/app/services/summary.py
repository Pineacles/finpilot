"""The agent's financial summary: one month of the same numbers the dashboard shows."""

from __future__ import annotations

import datetime as dt

from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas.summary import FinancialSummary, SummaryAccount, SummaryBill, SummaryCategory
from app.services import accounts as account_service
from app.services import budget_service, recurring_service, review
from app.services import stats as stats_service
from app.services.user_time import get_base_currency, user_today

UPCOMING_DAYS = 14
TOP_CATEGORIES = 10


async def financial_summary(db: AsyncSession, user_id: str, month: dt.date | None = None) -> FinancialSummary:
    """Income, expenses, top categories, budgets, bills due soon and balances for the month of `month`
    (the user's current month by default). Totals come from `stats.monthly_stats`, so they equal the
    dashboard's and exclude settlements, transfers and void rows."""
    today = await user_today(db, user_id)
    day = month or today
    stats = await stats_service.monthly_stats(db, user_id, year=day.year, month=day.month)
    current = stats["summary"]
    accounts = await account_service.list_accounts_with_balances(db, user_id)
    due_until = today + dt.timedelta(days=UPCOMING_DAYS)
    bills = [
        SummaryBill(
            name=r.name, amount=r.amount, currency=r.currency, frequency=r.frequency, due=r.next_due_date
        )
        for r in await recurring_service.list_recurring(db, user_id)
        if r.active and r.next_due_date <= due_until
    ]
    label = f"{day.year:04d}-{day.month:02d}"
    return FinancialSummary(
        month=label,
        currency=await get_base_currency(db, user_id),
        income=current["income"],
        expenses=current["expenses"],
        net=current["net"],
        transaction_count=current["txn_count"],
        previous_month_expenses=stats["comparison"]["expenses"]["previous"],
        top_categories=[
            SummaryCategory(category_id=c["id"], name=c["name"], total=c["total"], count=c["count"])
            for c in stats["categories"][:TOP_CATEGORIES]
        ],
        budgets=await budget_service.list_budgets(db, user_id),
        upcoming_bills=bills,
        accounts=[
            SummaryAccount(
                id=a["id"],
                name=a["name"],
                type=a["type"],
                currency=a["currency"],
                balance=a["balance"],
                owed=a["owed"],
            )
            for a in accounts
        ],
        open_review_items=await review.count_open(db, user_id),
        next={
            "monthly_review": f"/api/agent/monthly-review?month={label}",
            "transactions": f"/api/agent/transactions?from_date={day.replace(day=1).isoformat()}&counted=true",
            "review": "/api/agent/review",
            "reminders": "/api/agent/reminders",
        },
    )
