"""Money signals: what an assistant can raise unprompted, built only from existing data and services.

Each part reads a service the dashboard (or the monthly review) already uses and says nothing when it
has nothing to say. A signal's `key` stays the same while the fact stays the same (a budget in the
same period at the same level, the same new price, the same payment) and changes when the fact does,
so a caller can remember what it raised.

- budgets at 80 % or more of their period (`budget_service.list_budgets`), with the days left;
- a tracked recurring payment whose latest payment (within 45 days) differs from the tracked amount by
  at least the monthly review's price-change threshold;
- a recurring payment the dashboard's detector finds that is not tracked yet and still running;
- a payment of the last 14 days the monthly review's "unusual" rule flags;
- a salary (lines in the Salary category) that arrived in at least three of the last six months, has
  not arrived this month and is more than three days past the usual day;
- the bank balance minus the active tracked bills (in the base currency) due in the next 10 days,
  when it falls below zero or below a small buffer.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from statistics import median

from dateutil.relativedelta import relativedelta
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.money import ZERO, quantize_to, to_decimal
from app.models.categorization import Category
from app.models.ledger import Transaction
from app.models.planning import RecurringExpense
from app.schemas.agent import Signal, SignalsResponse
from app.services import baseline, budget_service, recurring_detection, review_reports
from app.services.stats import counts_in_flow
from app.services.user_time import get_base_currency, user_today

NEAR_LIMIT_PCT = Decimal(80)
PRICE_WINDOW_DAYS = 45
LARGE_WINDOW_DAYS = 14
SALARY_GRACE_DAYS = 3
SALARY_MIN_MONTHS = 3
BILL_WINDOW_DAYS = 10
LOW_BALANCE_BUFFER = Decimal(100)  # in the base currency
_LEVEL = {"alert": 0, "warning": 1, "info": 2}


def _fmt(value: Decimal, currency: str) -> str:
    return f"{quantize_to(value, '0.01')} {currency}"


def _days(n: int) -> str:
    return f"{n} day" if n == 1 else f"{n} days"


async def _budgets(db: AsyncSession, user_id: str, today: dt.date) -> list[Signal]:
    currencies = await budget_service.currency_map(db, user_id)
    out: list[Signal] = []
    for b in await budget_service.list_budgets(db, user_id):
        if b.pct_used < NEAR_LIMIT_PCT:
            continue
        start, end = budget_service.get_period_range(b.period, today)
        left = (end - today).days
        over = b.spent > b.amount
        currency = currencies.get(b.id, "")
        out.append(
            Signal(
                key=f"budget:{b.id}:{start.isoformat()}:{'over' if over else 'near'}",
                kind="budget_exceeded" if over else "budget_near_limit",
                severity="alert" if over else "warning",
                message=(
                    f"Budget '{b.name}' is "
                    f"{'over its limit' if over else 'at ' + str(quantize_to(b.pct_used, '1')) + ' %'}: "
                    f"{_fmt(b.spent, currency)} of {_fmt(b.amount, currency)} ({b.period}), "
                    f"{_days(left)} left in the period."
                ),
                ids={"budget_id": b.id},
            )
        )
    return out


async def _recurring(db: AsyncSession, user_id: str, today: dt.date) -> list[Signal]:
    out: list[Signal] = []
    tracked = list(
        (
            await db.execute(
                select(RecurringExpense)
                .where(RecurringExpense.user_id == user_id, RecurringExpense.active.is_(True))
                .order_by(RecurringExpense.id)
            )
        ).scalars()
    )
    since = today - dt.timedelta(days=PRICE_WINDOW_DAYS)
    rows = list(
        (
            await db.execute(
                select(Transaction)
                .where(
                    Transaction.user_id == user_id,
                    Transaction.date >= since,
                    Transaction.date <= today,
                    Transaction.amount < 0,
                    counts_in_flow(),
                )
                .order_by(Transaction.date, Transaction.id)
            )
        ).scalars()
    )
    latest: dict[str, Transaction] = {}
    for row in rows:  # oldest first: the last one wins
        latest[recurring_detection.normalize_merchant(row.merchant)] = row
    for rec in tracked:
        t = latest.get(recurring_detection.normalize_merchant(rec.name))
        if t is None or t.currency != rec.currency or not rec.amount:
            continue
        paid = abs(to_decimal(t.amount))
        diff = abs(paid - rec.amount)
        if (
            diff >= review_reports.PRICE_CHANGE_ABS
            and diff / rec.amount * 100 >= review_reports.PRICE_CHANGE_PCT
        ):
            out.append(
                Signal(
                    key=f"price_change:{rec.id}:{quantize_to(paid, '0.01')}",
                    kind="price_change",
                    severity="warning" if paid > rec.amount else "info",
                    message=(
                        f"'{rec.name}' was last paid at {_fmt(paid, rec.currency)} on {t.date.isoformat()}, "
                        f"but is tracked at {_fmt(rec.amount, rec.currency)}."
                    ),
                    ids={"recurring_id": rec.id, "transaction_id": t.id},
                )
            )
    for s in await recurring_detection.detect_recurring_expenses(db, user_id):
        if s.next_due_date + dt.timedelta(days=review_reports.MISSING_GRACE_DAYS) < today:
            continue  # it stopped: not a new subscription
        out.append(
            Signal(
                key=f"new_subscription:{recurring_detection.normalize_merchant(s.merchant)}",
                kind="new_subscription",
                severity="info",
                message=(
                    f"'{s.merchant}' looks like a {s.frequency} payment of {_fmt(s.amount, s.currency)} "
                    f"({s.occurrences} payments, last on {s.last_date.isoformat()}) that is not tracked yet."
                ),
                ids={"detected_merchant": s.merchant},
            )
        )
    return out


async def _large(db: AsyncSession, user_id: str, today: dt.date) -> list[Signal]:
    start = today - dt.timedelta(days=LARGE_WINDOW_DAYS - 1)
    return [
        Signal(
            key=f"large_payment:{u.transaction_id}",
            kind="large_payment",
            severity="info",
            message=(
                f"{u.date.isoformat()}: {_fmt(abs(u.amount), u.currency)} at {u.merchant}"
                + (
                    f", {u.factor} times the usual in {u.category_name or 'its category'}."
                    if u.rule == "large_for_category"
                    else ", a merchant not paid in the past year."
                )
            ),
            ids={"transaction_id": u.transaction_id},
        )
        for u in await review_reports.unusual_between(db, user_id, start, today)
    ]


async def _income(db: AsyncSession, user_id: str, today: dt.date) -> list[Signal]:
    this_month = today.replace(day=1)
    since = this_month - relativedelta(months=6)
    rows = (
        await db.execute(
            select(Transaction.date)
            .join(Category, Category.id == Transaction.category_id)
            .where(
                Transaction.user_id == user_id,
                Category.user_id == user_id,
                Category.name == "Salary",
                Transaction.amount > 0,
                Transaction.date >= since,
                Transaction.date <= today,
                counts_in_flow(),
            )
            .order_by(Transaction.date)
        )
    ).scalars()
    first_day: dict[dt.date, int] = {}
    for day in rows:
        first_day.setdefault(day.replace(day=1), day.day)
    if this_month in first_day:
        return []
    past = [d for m, d in first_day.items() if m < this_month]
    if len(past) < SALARY_MIN_MONTHS:
        return []
    usual = int(median(past))
    if today.day <= usual + SALARY_GRACE_DAYS:
        return []
    return [
        Signal(
            key=f"income_missing:{this_month.strftime('%Y-%m')}",
            kind="income_missing",
            severity="warning",
            message=(
                f"No salary has arrived in {this_month.strftime('%Y-%m')}; it came in "
                f"{len(past)} of the last six months, usually around day {usual}."
            ),
            ids={},
        )
    ]


async def _balance(db: AsyncSession, user_id: str, today: dt.date) -> list[Signal]:
    currency = await get_base_currency(db, user_id)
    horizon = today + dt.timedelta(days=BILL_WINDOW_DAYS)
    bills = list(
        (
            await db.execute(
                select(RecurringExpense)
                .where(
                    RecurringExpense.user_id == user_id,
                    RecurringExpense.active.is_(True),
                    RecurringExpense.currency == currency,
                    RecurringExpense.next_due_date >= today,
                    RecurringExpense.next_due_date <= horizon,
                )
                .order_by(RecurringExpense.next_due_date, RecurringExpense.id)
            )
        ).scalars()
    )
    if not bills:
        return []
    due = ZERO
    for rec in bills:
        due += rec.amount
        if rec.frequency == "weekly":
            day = rec.next_due_date + dt.timedelta(days=7)
            while day <= horizon:
                due += rec.amount
                day += dt.timedelta(days=7)
    cash = await baseline.bank_cash(db, user_id)
    projected = quantize_to(cash - due, "0.01")
    if projected >= LOW_BALANCE_BUFFER:
        return []
    below_zero = projected < 0
    return [
        Signal(
            key=f"low_balance:{bills[0].next_due_date.isoformat()}:{'zero' if below_zero else 'buffer'}",
            kind="low_balance",
            severity="alert" if below_zero else "warning",
            message=(
                f"Bank balance {_fmt(cash, currency)} minus {len(bills)} tracked "
                f"{'bill' if len(bills) == 1 else 'bills'} due by {horizon.isoformat()} "
                f"({_fmt(due, currency)}) leaves {_fmt(projected, currency)}"
                f"{'' if below_zero else ', under the ' + _fmt(LOW_BALANCE_BUFFER, currency) + ' buffer'}."
            ),
            ids={"recurring_id": [b.id for b in bills]},
        )
    ]


async def collect(db: AsyncSession, user_id: str) -> SignalsResponse:
    today = await user_today(db, user_id)
    found: list[Signal] = []
    for part in (_budgets, _recurring, _large, _income, _balance):
        found += await part(db, user_id, today)
    found.sort(key=lambda s: (_LEVEL[s.severity], s.key))
    return SignalsResponse(as_of=today, signals=found)
