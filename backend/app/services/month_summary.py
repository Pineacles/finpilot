"""The dashboard month tile: spent so far, card bills, safe to spend until payday.

Safe to spend = monthly spending plan - spent in the pay period (booked and pending, from the
payday on or before today up to today) - fixed items still due from today up to the next payday.
Both figures cover the same pay period, so safe to spend never goes negative just because the
calendar month and the pay period differ. The tile also shows spending of the calendar month. A card
purchase counts on the day it was made, so a card bill is shown beside the total and never added to
it. Payday and plan are per-user settings; unset ones give nulls.
"""

from __future__ import annotations

import calendar
import datetime as dt
from decimal import Decimal, InvalidOperation
from typing import Any

from dateutil.relativedelta import relativedelta
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.money import ZERO
from app.models.account import Account
from app.models.ledger import Transaction
from app.models.planning import RecurringExpense
from app.services import accounts as account_service
from app.services import stats
from app.services.recurring_detection import AMOUNT_ABS_TOLERANCE, AMOUNT_PCT_TOLERANCE
from app.services.settings import get_setting
from app.services.user_time import get_base_currency, user_today

_MONTHS = {"monthly": 1, "quarterly": 3, "yearly": 12}


def effective_payday(year: int, month: int, day: int) -> dt.date:
    """The payday of a month: `day` clamped to the month's last day, and a Saturday or Sunday moved
    back to the Friday before."""
    last = calendar.monthrange(year, month)[1]
    paid = dt.date(year, month, min(day, last))
    return paid - dt.timedelta(days=max(paid.weekday() - 4, 0))  # Sat -> 1 day, Sun -> 2 days


def _paydays_around(today: dt.date, day: int) -> list[dt.date]:
    """Effective paydays of the months before, of and after `today`'s month, oldest first. A weekend
    payday moves back, so next month's payday can fall into this month (or the month after's into next)."""
    first = today.replace(day=1)
    months = [first + relativedelta(months=k) for k in (-1, 0, 1, 2)]
    return [effective_payday(m.year, m.month, day) for m in months]


def next_payday(today: dt.date, day: int) -> dt.date:
    """The first payday on or after `today`."""
    return min(c for c in _paydays_around(today, day) if c >= today)


def period_start(today: dt.date, day: int) -> dt.date:
    """The payday on or before `today`: the start of the current pay period."""
    return max(c for c in _paydays_around(today, day) if c <= today)


def occurrences(first: dt.date, frequency: str, start: dt.date, end: dt.date) -> list[dt.date]:
    """Due dates of a recurring item from `start` up to but not including `end`. `first` may lie in
    the past (nobody advances it): the schedule continues from it."""
    found: list[dt.date] = []
    if frequency == "weekly":
        skipped = max(-((first - start).days // 7), 0)  # whole weeks before `start`
        current = first + dt.timedelta(weeks=skipped)
        while current < end:
            if current >= start:
                found.append(current)
            current += dt.timedelta(weeks=1)
        return found
    step = _MONTHS.get(frequency, 1)
    for k in range(0, 2400):
        current = first + relativedelta(months=k * step)  # from `first` each time: Jan 31 stays a month end
        if current >= end:
            break
        if current >= start:
            found.append(current)
    return found


def _read_payday(raw: str) -> int | None:
    text = raw.strip()
    return int(text) if text.isdigit() and 1 <= int(text) <= 31 else None


def _read_plan(raw: str) -> Decimal | None:
    try:
        value = Decimal(raw.strip()) if raw.strip() else None
    except InvalidOperation:
        return None
    return value if value is not None and value.is_finite() and value >= 0 else None


def _norm(name: str) -> str:
    return name.strip().lower()


def _same_payment(item: RecurringExpense, txn: Transaction) -> bool:
    """A booked row is the recurring item's payment: same merchant (or same name) and an amount
    within the tolerance the recurring detection uses."""
    same_merchant = (item.merchant_id is not None and item.merchant_id == txn.merchant_id) or (
        _norm(item.name) == _norm(txn.merchant)
    )
    gap = abs(abs(txn.amount) - abs(item.amount))
    return same_merchant and gap <= max(abs(item.amount) * AMOUNT_PCT_TOLERANCE, AMOUNT_ABS_TOLERANCE)


async def _booked_in_period(
    db: AsyncSession, user_id: str, start: dt.date, end: dt.date
) -> list[Transaction]:
    return list(
        (
            await db.execute(
                select(Transaction).where(
                    Transaction.user_id == user_id,
                    stats.counts_in_flow(),
                    Transaction.amount < 0,
                    Transaction.date >= start,
                    Transaction.date <= end,
                )
            )
        )
        .scalars()
        .all()
    )


async def _still_due(
    db: AsyncSession, user_id: str, today: dt.date, payday: dt.date, start: dt.date
) -> dict[str, Any]:
    rows = (
        (
            await db.execute(
                select(RecurringExpense)
                .where(RecurringExpense.user_id == user_id, RecurringExpense.active.is_(True))
                .order_by(RecurringExpense.next_due_date, RecurringExpense.id)
            )
        )
        .scalars()
        .all()
    )
    booked = await _booked_in_period(db, user_id, start, today)
    items: list[dict[str, Any]] = []
    for r in rows:
        ahead = occurrences(r.next_due_date, r.frequency, today, payday)
        # Payments already booked this period (early, or past due dates are the ones that were due)
        # settle the earliest coming due dates instead of being counted a second time.
        paid = sum(1 for t in booked if _same_payment(r, t)) - len(
            occurrences(r.next_due_date, r.frequency, start, today)
        )
        for due in ahead[max(paid, 0) :]:
            items.append(
                {
                    "id": r.id,
                    "name": r.name,
                    "amount": abs(r.amount),
                    "currency": r.currency,
                    "frequency": r.frequency,
                    "due_date": due,
                }
            )
    items.sort(key=lambda i: (i["due_date"], i["name"]))
    return {"total": sum((i["amount"] for i in items), ZERO), "items": items}


async def _card_bills(db: AsyncSession, user_id: str) -> list[dict[str, Any]]:
    cards = (
        (
            await db.execute(
                select(Account)
                .where(Account.user_id == user_id, Account.kind == "card", Account.archived_at.is_(None))
                .order_by(Account.name, Account.id)
            )
        )
        .scalars()
        .all()
    )
    bills = []
    for card in cards:
        owed = await account_service.card_owed(db, user_id, card)
        bills.append({"account_id": card.id, "name": card.name, "currency": card.currency, **owed})
    return bills


async def month_summary(db: AsyncSession, user_id: str) -> dict[str, Any]:
    today = await user_today(db, user_id)
    first, last = today.replace(day=1), today.replace(day=calendar.monthrange(today.year, today.month)[1])
    total = await stats.spent_between(db, user_id, first, last)
    pending = await stats.spent_between(db, user_id, first, last, pending_only=True)
    payday = _read_payday(await get_setting(db, user_id, "payday"))
    plan = _read_plan(await get_setting(db, user_id, "monthly_spending_plan"))

    upcoming = next_payday(today, payday) if payday else None
    since = period_start(today, payday) if payday else None
    period = None
    if since is not None:
        period_total = await stats.spent_between(db, user_id, since, today)
        period_pending = await stats.spent_between(db, user_id, since, today, pending_only=True)
        period = {"total": period_total, "pending": period_pending, "booked": period_total - period_pending}
    still_due = await _still_due(db, user_id, today, upcoming, since) if upcoming and since else None
    safe = (
        plan - period["total"] - still_due["total"]
        if plan is not None and still_due is not None and period is not None
        else None
    )
    return {
        "month": f"{today.year:04d}-{today.month:02d}",
        "as_of": today,
        "currency": await get_base_currency(db, user_id),
        "spent": {"total": total, "pending": pending, "booked": total - pending},
        "cards": await _card_bills(db, user_id),
        "monthly_plan": plan,
        "payday": payday,
        "period_start": since,
        "spent_period": period,
        "next_payday": upcoming,
        "days_to_payday": (upcoming - today).days if upcoming else None,
        "still_due": still_due,
        "safe_to_spend": safe,
        "needs_setup": [
            name for name, value in (("payday", payday), ("monthly_spending_plan", plan)) if value is None
        ],
    }
