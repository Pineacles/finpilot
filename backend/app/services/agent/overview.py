"""`GET /api/agent/overview` and `GET /api/agent/cards`: what an assistant reads first, in one call.

Everything here is assembled from the services the other routes use (the monthly review, the
review queue, the reminders, the balances), so each number equals the one its own route reports.
Every number comes with the filter (query parameters for `GET /transactions`) or ids that give its rows.
"""

from __future__ import annotations

import calendar
import datetime as dt
from decimal import Decimal

from dateutil.relativedelta import relativedelta
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFound
from app.core.money import ZERO, quantize_to
from app.models.account import Account
from app.models.ledger import CardStatement, Transaction
from app.models.user import User
from app.schemas.agent import (
    AgentCard,
    AgentOverview,
    CardBill,
    OverviewAccount,
    OverviewBudget,
    OverviewBudgetPace,
    OverviewCard,
    OverviewNetWorth,
    OverviewSpending,
    OverviewWaiting,
)
from app.schemas.monthly_review import BudgetLine
from app.services import accounts as account_service
from app.services import card_statements, review, transaction_service
from app.services import overview as dashboard_overview
from app.services.transaction_service import TransactionFilter
from app.services.user_time import user_today

WATCH_PCT = Decimal(80)  # a budget with this share used is on watch
LATEST_DEFAULT, LATEST_MAX = 8, 50
MAX_BILL_MONTHS = 60
BUDGET_STATUS = {"exceeded": "over", "near_limit": "watch", "ok": "ok"}
NOTES = [
    "Pending rows count in spending on their event date; `estimated_spending` and `owed_estimated` are the "
    "parts that are still estimates until a statement line replaces them.",
    "`status` of a budget: over = spent above the limit, watch = 80 % or more used, ok otherwise.",
    "`next_bill_date` is the last bill's day of the month one month on; it is a guess, not the issuer's date.",
]


def _budget(line: BudgetLine) -> OverviewBudget:
    return OverviewBudget(
        budget_id=line.budget_id,
        name=line.name,
        currency=line.currency,
        limit=line.limit,
        spent=line.spent,
        remaining=line.remaining,
        pct_used=line.pct_used,
        status=BUDGET_STATUS.get(line.status, "ok"),
        filter=line.filter,
    )


def _budget_pace(
    lines: list[BudgetLine], currency: str, start: dt.date, as_of: dt.date
) -> OverviewBudgetPace | None:
    """The monthly budgets in the base currency together, against the share of the month that has passed."""
    same = [b for b in lines if b.currency == currency]
    total = sum((b.limit for b in same), ZERO)
    if not same or total == 0:
        return None
    spent = sum((b.spent for b in same), ZERO)
    days = calendar.monthrange(start.year, start.month)[1]
    elapsed = quantize_to(Decimal((as_of - start).days + 1) / days * 100, "0.01")
    used = quantize_to(spent / total * 100, "0.01")
    status = "over" if spent > total else "watch" if used > elapsed else "ok"
    return OverviewBudgetPace(
        budget_total=total,
        spent=spent,
        pct_used=used,
        pct_of_month_elapsed=elapsed,
        status=status,
    )


async def _next_bill(
    db: AsyncSession, user_id: str, card: Account, today: dt.date
) -> tuple[dt.date | None, CardStatement | None]:
    latest = (
        await db.execute(
            select(CardStatement)
            .where(CardStatement.user_id == user_id, CardStatement.card_account_id == card.id)
            .order_by(CardStatement.bill_date.desc(), CardStatement.id)
            .limit(1)
        )
    ).scalar_one_or_none()
    if latest is None:
        return None, None
    months = 1
    nxt = latest.bill_date + relativedelta(months=months)
    while nxt < today and months < MAX_BILL_MONTHS:
        months += 1
        nxt = latest.bill_date + relativedelta(months=months)
    return nxt, latest


async def card_lines(
    db: AsyncSession, user_id: str, today: dt.date, card_id: str | None = None
) -> list[AgentCard]:
    """Every active card (or the one asked for) with what is owed: booked, pending and the estimated share."""
    query = select(Account).where(
        Account.user_id == user_id, Account.kind == "card", Account.archived_at.is_(None)
    )
    if card_id is not None:
        query = query.where(Account.id == card_id)
    cards = (await db.execute(query.order_by(Account.name, Account.id))).scalars().all()
    if card_id is not None and not cards:
        raise NotFound("Card not found")
    out = []
    for card in cards:
        owed = await account_service.card_owed(db, user_id, card)
        next_bill, latest = await _next_bill(db, user_id, card, today)
        bill = None
        if latest is not None:
            bill = CardBill.model_validate(
                await card_statements.statement_view(db, user_id, latest)
                | {
                    "card_name": card.name,
                    "currency": card.currency,
                }
            )
        out.append(
            AgentCard(
                account_id=card.id,
                name=card.name,
                currency=card.currency,
                owed=owed["owed"],
                owed_booked=owed["owed_confirmed"],
                owed_pending=owed["owed_pending"],
                owed_estimated=owed["owed_estimated"],
                next_bill_date=next_bill,
                pending_filter={"account_id": card.id, "status": "pending", "kind": "regular"},
                estimated_filter={
                    "account_id": card.id,
                    "status": "pending",
                    "kind": "regular",
                    "estimated": "true",
                },
                latest_bill=bill,
            )
        )
    return out


async def _bank_card_change(
    db: AsyncSession, user_id: str, start: dt.date, end: dt.date
) -> tuple[Decimal, list[str]]:
    ids = list(
        (
            await db.execute(
                select(Account.id)
                .where(Account.user_id == user_id, Account.kind.in_(("bank", "card")))
                .order_by(Account.id)
            )
        ).scalars()
    )
    total = (
        await db.execute(
            select(func.coalesce(func.sum(Transaction.amount), 0)).where(
                Transaction.user_id == user_id,
                Transaction.account_id.in_(ids),
                Transaction.status != "void",
                Transaction.date >= start,
                Transaction.date <= end,
            )
        )
    ).scalar_one()
    return Decimal(total), ids


async def build(db: AsyncSession, user_id: str, month: dt.date | None, latest: int) -> AgentOverview:
    today = await user_today(db, user_id)
    report = await review.monthly_review(db, user_id, month or today, today)
    t = report.totals
    queue = await review.get_queue(db, user_id)
    user = await db.get(User, user_id)
    if user is None:
        raise NotFound("User not found")
    worth = await dashboard_overview.build_overview(db, user)
    shown_end = report.as_of
    change, change_ids = await _bank_card_change(db, user_id, report.from_date, shown_end)
    accounts = await account_service.list_accounts_with_balances(db, user_id)
    return AgentOverview(
        spending=OverviewSpending(
            month=report.month,
            from_date=report.from_date,
            to_date=report.to_date,
            as_of=report.as_of,
            in_progress=report.in_progress,
            currency=report.currency,
            income=t.income,
            spending=t.spending,
            net=t.net,
            estimated_spending=t.estimated_spending,
            transaction_count=t.transaction_count,
            income_filter=t.income_filter,
            spending_filter=t.spending_filter,
            pace_vs_trailing_3m=t.spending_vs_trailing_3m_avg,
            pace_vs_last_year=t.spending_vs_last_year,
        ),
        budget_pace=_budget_pace(report.budgets, report.currency, report.from_date, report.as_of),
        budgets=[_budget(b) for b in report.budgets],
        cards=[
            OverviewCard(**c.model_dump(exclude={"latest_bill"}))
            for c in await card_lines(db, user_id, today)
        ],
        waiting=OverviewWaiting(
            review_total=sum(queue.counts.values()),
            review_by_kind=queue.counts,
            missing_statements=await review.statement_reminders(db, user_id, today),
            mail_connection_failing=queue.counts.get("mail_connection", 0) > 0,
        ),
        latest_transactions=await transaction_service.list_transactions(
            db, user_id, flt=TransactionFilter(), limit=latest
        ),
        latest_filter={"limit": str(latest)},
        net_worth=OverviewNetWorth(
            currency=report.currency,
            net_worth=worth.net_worth,
            portfolio_value=worth.portfolio_value,
            portfolio_pnl=worth.portfolio_pnl,
            portfolio_pnl_pct=worth.portfolio_pnl_pct,
            bank_card_change_month=change,
            change_account_ids=change_ids,
        ),
        accounts=[
            OverviewAccount(
                account_id=a["id"],
                name=a["name"],
                type=a["type"],
                currency=a["currency"],
                complete_through=a["reconciled_through"],
            )
            for a in accounts
        ],
        notes=NOTES,
    )
