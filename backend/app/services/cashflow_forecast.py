"""Cash-flow projection: where each bank account is heading over the next 30, 60 and 90 days.

Built only from what the ledger and the owner's plan say, and every assumption is returned with the
numbers so the owner can judge them:

- starting point: today's balance of every bank and cash account;
- recurring income: income that arrived at a regular interval (salary, for example);
- recurring spending: subscriptions the owner has not ignored or cancelled, plus tracked recurring
  expenses; an item that is late is assumed to arrive tomorrow, one that looks stopped is left out;
- everyday spending: the overall budget if there is one, else each category budget plus the
  trailing average of categories without a budget, always minus what the recurring items already
  cover; with no budget at all, the trailing 90-day average of spending that is not recurring. It is
  spread evenly over the days and taken from the account that sees most activity.

Only amounts in the user's base currency enter the projection; an account in another currency is
projected from its own recurring items only and left out of the total.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from dateutil.relativedelta import relativedelta
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.money import ZERO, quantize_to
from app.models.account import Account
from app.models.planning import Budget, RecurringExpense
from app.models.qr_bills import QrBill
from app.models.user import User
from app.services import accounts as account_service
from app.services import subscriptions as subs_service
from app.services.category_averages import monthly_equivalent
from app.services.recurring_detection import normalize_merchant
from app.services.user_time import user_today

MILESTONES = (30, 60, 90)
HORIZON_MAX = 90
HISTORY_DAYS = 90
_FORECAST_KINDS = ("bank", "cash")


@dataclass
class Event:
    date: date
    label: str
    amount: Decimal  # signed
    kind: str  # income | subscription | recurring | bill
    account_id: str | None
    currency: str


def _shift(first: date, frequency: str, n: int) -> date:
    if frequency == "weekly":
        return first + relativedelta(weeks=n)
    if frequency == "quarterly":
        return first + relativedelta(months=3 * n)
    if frequency == "yearly":
        return first + relativedelta(years=n)
    return first + relativedelta(months=n)


def occurrences(first: date, frequency: str, today: date, horizon_end: date) -> list[date]:
    """Dates of a recurring item after today up to the horizon. A date that has already passed is taken to
    arrive tomorrow (the item is late); later dates keep the original rhythm."""
    days: list[date] = []
    n = 0
    while True:
        # Anchored on the first date, so "the 31st" does not drift after a short month.
        when = _shift(first, frequency, n)
        n += 1
        if when > horizon_end:
            break
        if when <= today:
            if n == 1:  # late: arrives tomorrow, the rhythm continues from there
                days.append(today + timedelta(days=1))
            continue
        days.append(when)
    return days


async def _primary_account(
    db: AsyncSession, user_id: str, accts: list[Account], flow_rows: list
) -> str | None:
    counts: dict[str, int] = defaultdict(int)
    for row in flow_rows:
        if row.account_id:
            counts[row.account_id] += 1
    ids = {a.id for a in accts}
    ranked = sorted(
        ((counts.get(a.id, 0), a.name, a.id) for a in accts if a.id in ids), key=lambda t: (-t[0], t[1])
    )
    return ranked[0][2] if ranked else None


async def _budget_monthly(
    db: AsyncSession, user_id: str, today: date, currency: str
) -> tuple[Decimal | None, dict[str, Decimal]]:
    rows = (
        (
            await db.execute(
                select(Budget).where(
                    Budget.user_id == user_id,
                    Budget.currency == currency,
                    Budget.start_date <= today,
                    (Budget.end_date.is_(None)) | (Budget.end_date >= today),
                )
            )
        )
        .scalars()
        .all()
    )
    overall: Decimal | None = None
    per_category: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for b in rows:
        monthly = monthly_equivalent(b.amount, b.period)
        if b.category_id is None:
            overall = (overall or ZERO) + monthly
        else:
            per_category[b.category_id] += monthly
    return overall, dict(per_category)


async def build(db: AsyncSession, user: User, days: int = HORIZON_MAX) -> dict[str, object]:
    today = await user_today(db, user.id)
    end = today + timedelta(days=days)
    currency = user.base_currency
    assumptions: list[tuple[str, str]] = []

    flow = await subs_service.load_flow(db, user.id, today)
    accts = [a for a in await account_service.get_accounts(db, user.id) if a.kind in _FORECAST_KINDS]
    balances = {a.id: await account_service.compute_account_balance(db, user.id, a) for a in accts}
    primary = await _primary_account(db, user.id, accts, flow)

    # Recurring spending
    detected = subs_service.detect(subs_service.spending(flow), today)
    await subs_service.apply_decisions(db, user.id, detected)
    tracked = (
        (
            await db.execute(
                select(RecurringExpense).where(
                    RecurringExpense.user_id == user.id, RecurringExpense.active.is_(True)
                )
            )
        )
        .scalars()
        .all()
    )
    tracked_keys = {normalize_merchant(t.name) for t in tracked}
    events: list[Event] = []
    recurring_monthly = ZERO
    recurring_by_category: dict[str | None, Decimal] = defaultdict(lambda: ZERO)
    recurring_keys: set[str] = set()
    used_subs = 0
    for s in detected:
        recurring_keys.add(s.key)
        if not s.counts or s.key in tracked_keys:
            continue
        used_subs += 1
        recurring_monthly += s.monthly_cost if s.currency == currency else ZERO
        if s.currency == currency:
            recurring_by_category[s.category_id] += s.monthly_cost
        for d in occurrences(s.next_expected, s.frequency, today, end):
            events.append(
                Event(d, s.merchant, -s.amount, "subscription", s.account_id or primary, s.currency)
            )
    for t in tracked:
        recurring_keys.add(normalize_merchant(t.name))
        if t.currency == currency:
            monthly = subs_service.monthly_cost(t.amount, t.frequency)
            recurring_monthly += monthly
            recurring_by_category[t.category_id] += monthly
        for d in occurrences(t.next_due_date, t.frequency, today, end):
            events.append(Event(d, t.name, -t.amount, "recurring", t.account_id or primary, t.currency))
    assumptions.append(
        (
            "recurring_spending",
            f"{used_subs} detected subscriptions and {len(tracked)} tracked recurring expenses repeat at their "
            "usual interval. Ignored, cancelled and stopped subscriptions are left out; a late one is assumed "
            "to arrive tomorrow.",
        )
    )

    # Saved QR-bills still to pay: on their due date, an overdue one tomorrow
    bills = (
        (
            await db.execute(
                select(QrBill).where(
                    QrBill.user_id == user.id,
                    QrBill.status == "open",
                    QrBill.amount.is_not(None),
                    QrBill.due_date.is_not(None),
                    QrBill.due_date <= end,
                )
            )
        )
        .scalars()
        .all()
    )
    for b in bills:
        if b.amount is None or b.due_date is None:
            continue
        events.append(
            Event(
                max(b.due_date, today + timedelta(days=1)),
                b.creditor_name,
                -b.amount,
                "bill",
                primary,
                b.currency,
            )
        )
    if bills:
        assumptions.append(
            (
                "bills",
                f"{len(bills)} saved QR-bills with a due date are paid on that date (an overdue one tomorrow).",
            )
        )

    # Recurring income
    incomes = subs_service.detect(subs_service.income(flow), today)
    used_income = 0
    for i in incomes:
        if i.stopped:
            continue
        used_income += 1
        for d in occurrences(i.next_expected, i.frequency, today, end):
            events.append(Event(d, i.merchant, i.amount, "income", i.account_id or primary, i.currency))
    assumptions.append(
        (
            "recurring_income",
            f"{used_income} regular income sources repeat at their usual interval and amount."
            if used_income
            else "No regular income was found, so nothing is expected to come in.",
        )
    )

    # Everyday spending
    overall, per_category = await _budget_monthly(db, user.id, today, currency)
    since = today - timedelta(days=HISTORY_DAYS)
    variable_rows = [
        c
        for c in subs_service.spending(flow)
        if c.date >= since and c.currency == currency and normalize_merchant(c.merchant) not in recurring_keys
    ]
    hist_by_category: dict[str | None, Decimal] = defaultdict(lambda: ZERO)
    for c in variable_rows:
        hist_by_category[c.category_id] += c.amount
    hist_monthly = {k: quantize_to(v * 30 / HISTORY_DAYS, "0.01") for k, v in hist_by_category.items()}
    if overall is not None:
        variable_monthly = max(overall - recurring_monthly, ZERO)
        assumptions.append(
            (
                "everyday_spending",
                f"Everyday spending follows your overall budget of {overall} a month, minus the recurring items above.",
            )
        )
    elif per_category:
        budgeted = sum(
            (max(b - recurring_by_category.get(cid, ZERO), ZERO) for cid, b in per_category.items()), ZERO
        )
        unbudgeted = sum((v for k, v in hist_monthly.items() if k is None or k not in per_category), ZERO)
        variable_monthly = budgeted + unbudgeted
        assumptions.append(
            (
                "everyday_spending",
                f"Everyday spending follows your category budgets ({len(per_category)} categories), minus recurring items in "
                f"the same category, plus the last {HISTORY_DAYS} days' average of categories without a budget.",
            )
        )
    else:
        variable_monthly = sum(hist_monthly.values(), ZERO)
        assumptions.append(
            (
                "everyday_spending",
                f"No budgets are set, so everyday spending is the last {HISTORY_DAYS} days' average of payments that are not recurring.",
            )
        )
    daily_variable = variable_monthly * 12 / 365
    assumptions.append(
        ("spread", "Everyday spending is spread evenly over the days and taken from your most used account.")
    )
    other = sorted({a.currency for a in accts if a.currency != currency})
    if other:
        assumptions.append(
            (
                "currency",
                f"Accounts in {', '.join(other)} are projected on their own recurring items and are not in the total.",
            )
        )
    assumptions.append(
        (
            "scope",
            "Bank and cash accounts only. Credit card purchases are everyday spending when they are made; "
            "portfolio value, one-off bills and unexpected income are not predicted.",
        )
    )

    # Walk the days
    by_day: dict[tuple[str | None, int], Decimal] = defaultdict(lambda: ZERO)
    kept: list[Event] = []
    account_ids = {a.id for a in accts}
    for e in events:
        target = e.account_id if e.account_id in account_ids else primary
        if target is None:
            continue
        acct_currency = next(a.currency for a in accts if a.id == target)
        if e.currency != acct_currency:
            continue
        e.account_id = target
        kept.append(e)
        by_day[(target, (e.date - today).days)] += e.amount

    series: dict[str, list[Decimal]] = {}
    for a in accts:
        bal = balances[a.id]
        points = [bal]
        for n in range(1, days + 1):
            bal += by_day.get((a.id, n), ZERO)
            if a.id == primary and a.currency == currency:
                bal -= daily_variable
            points.append(bal)
        series[a.id] = [quantize_to(p, "0.01") for p in points]

    def milestones(values: list[Decimal]) -> list[dict[str, object]]:
        return [{"days": m, "balance": values[m]} for m in MILESTONES if m <= days]

    def lowest(values: list[Decimal]) -> dict[str, object]:
        i = min(range(len(values)), key=lambda k: (values[k], k))
        return {"date": today + timedelta(days=i), "balance": values[i]}

    account_rows = [
        {
            "id": a.id,
            "name": a.name,
            "currency": a.currency,
            "start": series[a.id][0],
            "milestones": milestones(series[a.id]),
            "lowest": lowest(series[a.id]),
            "series": series[a.id],
        }
        for a in accts
    ]
    base_accts = [a for a in accts if a.currency == currency]
    total_series = [
        quantize_to(sum((series[a.id][n] for a in base_accts), ZERO), "0.01") for n in range(days + 1)
    ]
    total = (
        {
            "start": total_series[0],
            "milestones": milestones(total_series),
            "lowest": lowest(total_series),
            "series": total_series,
        }
        if base_accts
        else None
    )
    kept.sort(key=lambda e: (e.date, e.label))
    return {
        "as_of": today,
        "horizon_days": days,
        "currency": currency,
        "dates": [today + timedelta(days=n) for n in range(days + 1)],
        "total": total,
        "accounts": account_rows,
        "events": [
            {
                "date": e.date,
                "label": e.label,
                "amount": quantize_to(e.amount, "0.01"),
                "kind": e.kind,
                "account_id": e.account_id,
            }
            for e in kept
        ],
        "assumptions": [{"kind": k, "text": t} for k, t in assumptions],
    }
