"""Subscriptions: recurring charges found in the transactions, and what the owner decided about each.

A subscription is a merchant that charged the same amount (give or take a price change) at a regular
interval: weekly, monthly, quarterly or yearly. Nothing is stored about the charges themselves; every
request reads the ledger, so a new charge or a price change shows up at once. Only the owner's decision
(confirmed, ignored, cancelled) is stored, per normalised merchant name.

Spending only: money coming in (salary, rent received) is not a subscription. Transfers, card bill
settlements and confirmed-trip payments are left out like everywhere else (`counts_in_flow`).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, timedelta
from decimal import Decimal

from dateutil.relativedelta import relativedelta
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.money import ZERO, quantize_to, to_decimal
from app.models.enums import SubscriptionStatus
from app.models.ledger import Transaction
from app.models.planning import SubscriptionState
from app.services.recurring_detection import normalize_merchant
from app.services.stats import counts_in_flow
from app.services.user_time import user_today

HISTORY_DAYS = 900
KEY_MAX = 200

# (name, nominal gap in days, tolerance in days, charges needed, months per charge)
_PERIODS: list[tuple[str, int, int, int]] = [
    ("weekly", 7, 2, 4),
    ("monthly", 30, 5, 3),
    ("quarterly", 91, 8, 3),
    ("yearly", 365, 15, 2),
]
_MONTHS_PER_YEAR_FACTOR: dict[str, Decimal] = {
    "weekly": Decimal(52),
    "monthly": Decimal(12),
    "quarterly": Decimal(4),
    "yearly": Decimal(1),
}
# Every charge of the run must be within this share of the latest one (and 2 units), otherwise it is
# varying spending at a shop and not a plan with a price.
AMOUNT_BAND = Decimal("0.35")
AMOUNT_BAND_MIN = Decimal(2)
# A change smaller than this share of the price (and 0.50) is rounding or tax, not a new price.
PRICE_CHANGE_PCT = Decimal("0.01")
PRICE_CHANGE_MIN = Decimal("0.50")
PRICE_CHANGE_WINDOW_DAYS = 365
# The next charge is "late" this many days past its date, and "stopped" after two periods.
LATE_GRACE_DAYS = 5

SUGGESTED = "suggested"


@dataclass(frozen=True)
class Charge:
    """One payment, the only thing detection reads."""

    date: date
    merchant: str
    amount: Decimal  # positive: what was paid (or, for income detection, what was received)
    currency: str
    category_id: str | None = None
    account_id: str | None = None


@dataclass(frozen=True)
class PriceChange:
    previous: Decimal
    current: Decimal
    pct: Decimal
    since: date  # the first charge at the new price


@dataclass
class Subscription:
    key: str
    merchant: str
    currency: str
    frequency: str
    amount: Decimal  # the latest charge
    monthly_cost: Decimal
    yearly_cost: Decimal
    first_date: date
    last_date: date
    next_expected: date
    occurrences: int
    late: bool  # the next charge is past due
    stopped: bool  # two periods without a charge: probably over
    price_change: PriceChange | None
    category_id: str | None = None
    account_id: str | None = None
    status: str = SUGGESTED
    cancelled_on: date | None = None
    charged_after_cancel: bool = False

    @property
    def counts(self) -> bool:
        """Included in the totals: not ignored, not cancelled, not stopped."""
        return self.status in (SUGGESTED, SubscriptionStatus.CONFIRMED) and not self.stopped


def monthly_cost(amount: Decimal, frequency: str) -> Decimal:
    return quantize_to(amount * _MONTHS_PER_YEAR_FACTOR[frequency] / 12, "0.01")


def yearly_cost(amount: Decimal, frequency: str) -> Decimal:
    return quantize_to(amount * _MONTHS_PER_YEAR_FACTOR[frequency], "0.01")


def next_after(last: date, frequency: str) -> date:
    if frequency == "weekly":
        return last + relativedelta(weeks=1)
    if frequency == "quarterly":
        return last + relativedelta(months=3)
    if frequency == "yearly":
        return last + relativedelta(years=1)
    return last + relativedelta(months=1)


def _period_of(gap: int) -> tuple[str, int, int, int] | None:
    for period in _PERIODS:
        if abs(gap - period[1]) <= period[2]:
            return period
    return None


def _merge_same_day(charges: list[Charge]) -> list[Charge]:
    """One entry per day (two payments on a day are one charge for gap purposes), oldest first."""
    by_day: dict[date, Charge] = {}
    for c in sorted(charges, key=lambda c: c.date):
        prev = by_day.get(c.date)
        by_day[c.date] = c if prev is None else replace(c, amount=prev.amount + c.amount)
    return list(by_day.values())


def _trailing_run(charges: list[Charge]) -> tuple[tuple[str, int, int, int], list[Charge]] | None:
    """The newest stretch of charges whose gaps all match the period of the last gap."""
    if len(charges) < 2:
        return None
    period = _period_of((charges[-1].date - charges[-2].date).days)
    if period is None:
        return None
    run = [charges[-1]]
    for older in reversed(charges[:-1]):
        gap = (run[0].date - older.date).days
        if abs(gap - period[1]) > period[2]:
            break
        run.insert(0, older)
    if len(run) < period[3]:
        return None
    return period, run


def _in_band(run: list[Charge]) -> list[Charge]:
    """The newest charges within the amount band of the latest one; older ones are another plan."""
    latest = run[-1].amount
    band = max(latest * AMOUNT_BAND, AMOUNT_BAND_MIN)
    kept = [run[-1]]
    for c in reversed(run[:-1]):
        if abs(c.amount - latest) > band:
            break
        kept.insert(0, c)
    return kept


def _price_change(run: list[Charge], today: date) -> PriceChange | None:
    latest = run[-1].amount
    threshold = max(latest * PRICE_CHANGE_PCT, PRICE_CHANGE_MIN)
    for i in range(len(run) - 2, -1, -1):
        if abs(run[i].amount - latest) > threshold:
            since = run[i + 1].date
            if (today - since).days > PRICE_CHANGE_WINDOW_DAYS:
                return None
            previous = run[i].amount
            pct = quantize_to((latest - previous) / previous * 100, "0.1")
            return PriceChange(previous=previous, current=latest, pct=pct, since=since)
    return None


def detect(charges: list[Charge], today: date) -> list[Subscription]:
    """Subscriptions among already-fetched spending. Pure: no database, no clock."""
    groups: dict[tuple[str, str], list[Charge]] = {}
    for c in charges:
        key = normalize_merchant(c.merchant)[:KEY_MAX]
        if key and c.amount > 0:
            groups.setdefault((key, c.currency), []).append(c)

    found: list[Subscription] = []
    for (key, currency), items in groups.items():
        found_run = _trailing_run(_merge_same_day(items))
        if found_run is None:
            continue
        (frequency, nominal, tolerance, needed), run = found_run
        run = _in_band(run)
        if len(run) < needed:
            continue
        last = run[-1]
        nxt = next_after(last.date, frequency)
        found.append(
            Subscription(
                key=key,
                merchant=last.merchant,
                currency=currency,
                frequency=frequency,
                amount=last.amount,
                monthly_cost=monthly_cost(last.amount, frequency),
                yearly_cost=yearly_cost(last.amount, frequency),
                first_date=run[0].date,
                last_date=last.date,
                next_expected=nxt,
                occurrences=len(run),
                late=today > nxt + timedelta(days=max(tolerance, LATE_GRACE_DAYS)),
                stopped=today > nxt + timedelta(days=2 * nominal),
                price_change=_price_change(run, today),
                category_id=last.category_id,
                account_id=last.account_id,
            )
        )
    found.sort(key=lambda s: (-s.monthly_cost, s.key))
    return found


def _apply_state(subs: list[Subscription], states: dict[str, SubscriptionState]) -> None:
    for s in subs:
        state = states.get(s.key)
        if state is None:
            continue
        s.status = state.status
        s.cancelled_on = state.cancelled_on
        s.charged_after_cancel = (
            state.status == SubscriptionStatus.CANCELLED
            and state.cancelled_on is not None
            and s.last_date > state.cancelled_on
        )


async def load_flow(db: AsyncSession, user_id: str, today: date) -> list[Charge]:
    """Income and spending of the history window, signed: `amount` is negative for money out."""
    rows = await db.execute(
        select(
            Transaction.date,
            Transaction.merchant,
            Transaction.amount,
            Transaction.currency,
            Transaction.category_id,
            Transaction.account_id,
        ).where(
            Transaction.user_id == user_id,
            counts_in_flow(),
            Transaction.date >= today - timedelta(days=HISTORY_DAYS),
        )
    )
    return [Charge(d, m or "", to_decimal(a), c, cat, acc) for d, m, a, c, cat, acc in rows.all()]


def spending(flow: list[Charge]) -> list[Charge]:
    return [replace(c, amount=-c.amount) for c in flow if c.amount < 0]


def income(flow: list[Charge]) -> list[Charge]:
    return [c for c in flow if c.amount > 0]


async def apply_decisions(db: AsyncSession, user_id: str, subs: list[Subscription]) -> None:
    states = {
        s.key: s
        for s in (await db.execute(select(SubscriptionState).where(SubscriptionState.user_id == user_id)))
        .scalars()
        .all()
    }
    _apply_state(subs, states)


async def list_subscriptions(db: AsyncSession, user_id: str) -> list[Subscription]:
    today = await user_today(db, user_id)
    subs = detect(spending(await load_flow(db, user_id, today)), today)
    await apply_decisions(db, user_id, subs)
    return subs


class SubscriptionNotFoundError(Exception):
    """The key is not a subscription this user has (any more)."""


async def set_status(
    db: AsyncSession,
    user_id: str,
    key: str,
    status: str,
    cancelled_on: date | None = None,
) -> Subscription:
    """Record the owner's decision (`suggested` clears it) and flush; the caller audits and commits."""
    subs = await list_subscriptions(db, user_id)
    sub = next((s for s in subs if s.key == key), None)
    if sub is None:
        raise SubscriptionNotFoundError(key)
    if status == SUGGESTED:
        await db.execute(
            delete(SubscriptionState).where(
                SubscriptionState.user_id == user_id, SubscriptionState.key == key
            )
        )
        sub.status, sub.cancelled_on, sub.charged_after_cancel = SUGGESTED, None, False
        return sub
    today = await user_today(db, user_id)
    when = (cancelled_on or today) if status == SubscriptionStatus.CANCELLED else None
    stmt = pg_insert(SubscriptionState).values(user_id=user_id, key=key, status=status, cancelled_on=when)
    await db.execute(
        stmt.on_conflict_do_update(
            index_elements=["user_id", "key"],
            set_={"status": status, "cancelled_on": when, "updated_at": func.now()},
        )
    )
    sub.status, sub.cancelled_on = status, when
    sub.charged_after_cancel = when is not None and sub.last_date > when
    return sub


@dataclass
class Total:
    currency: str
    monthly: Decimal = ZERO
    yearly: Decimal = ZERO
    count: int = 0


def totals(subs: list[Subscription]) -> list[Total]:
    """Monthly and yearly cost of what counts, per currency (amounts in different currencies never add)."""
    per: dict[str, Total] = {}
    for s in subs:
        if not s.counts:
            continue
        row = per.setdefault(s.currency, Total(s.currency))
        row.monthly += s.monthly_cost
        row.yearly += s.yearly_cost
        row.count += 1
    return sorted(per.values(), key=lambda r: -r.monthly)
