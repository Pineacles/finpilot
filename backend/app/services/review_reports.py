"""The monthly review and the statement reminders (re-exported by `app.services.review`).

`monthly_review` answers "how did the month go" for an assistant, and every number in it can be
reproduced from the transactions behind it: a `filter` is a set of query parameters for
`GET /api/agent/transactions` (`counted=true` is the same condition as the dashboard stats: regular
rows only, never settlements, transfers or void/soft-deleted rows), and ids are listed where a row
set is short. Estimated amounts (a live foreign-currency purchase the statement has not replaced yet)
are part of the sums and reported separately as `estimated`.

The rule for "unusual" transactions, documented because an assistant explains it to the user:
a spending transaction of the month is unusual when it is at least `LARGE_FLOOR` and either
(a) `large_for_category`: at least `LARGE_FACTOR` times the median spend of its category over the
previous 12 months (with at least `MIN_SAMPLES` transactions there), or
(b) `new_merchant_large`: its merchant has no spending transaction in the previous 12 months and the
amount is at least `NEW_MERCHANT_FLOOR`. Largest first, at most `UNUSUAL_MAX`.
"""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from statistics import median

from dateutil.relativedelta import relativedelta
from sqlalchemy import ColumnElement, case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors import registry
from app.core import clock
from app.core.config import settings as app_settings
from app.core.errors import Invalid
from app.core.money import ZERO, quantize_to
from app.models.account import Account
from app.models.categorization import Category
from app.models.enums import BatchStatus, NotificationStatus
from app.models.ledger import CardStatement, ImportBatch, Notification, Transaction, TransactionSplit
from app.models.planning import Budget
from app.schemas.monthly_review import (
    BillCheckLine,
    BudgetLine,
    CardOwedLine,
    CategoryLine,
    Comparison,
    CountWithFilter,
    DataQuality,
    Filter,
    MerchantLine,
    MonthlyReview,
    Reminder,
    SilentFeedLine,
    SubscriptionLine,
    Subscriptions,
    Totals,
    UnreconciledLine,
    UnusualLine,
)
from app.services import accounts as account_service
from app.services import recurring_detection
from app.services.settings import get_setting
from app.services.stats import (
    SPLIT_JOIN,
    counts_in_flow,
    income_amount,
    is_spending_line,
    is_spending_row,
    line_category_id,
    line_spend,
    spend_amount,
)
from app.services.user_time import get_base_currency, user_today

DEFAULT_REMINDER_DAY = 5
MAX_REMINDER_DAY = 28
SILENT_DAYS = 7  # no notification for this many days while a statement shows activity
TOP_MERCHANTS = 10
UNUSUAL_MAX = 10
IDS_MAX = 25
LARGE_FACTOR = Decimal(3)
MIN_SAMPLES = 5
LARGE_FLOOR = Decimal(50)
NEW_MERCHANT_FLOOR = Decimal(200)
HISTORY_MONTHS = 12
MISSING_GRACE_DAYS = 3  # a recurring payment is "missing" this long after its expected date
PRICE_CHANGE_ABS = Decimal("0.50")
PRICE_CHANGE_PCT = Decimal(3)
NEAR_LIMIT_PCT = Decimal(80)
UNCATEGORIZED = "Uncategorized"

NOTES = [
    "Settlements (card bill payments), transfers, adjustments, void and soft-deleted rows never count.",
    "Pending rows count on their event date; `estimated` is the part of a sum that is still an estimate.",
    "A filter is a set of query parameters for GET /api/agent/transactions; its rows add up to the number.",
    "Sums add amounts as stored; `foreign_currency_rows` counts rows in another currency than `currency`.",
]


def valid_reminder_day(value: str) -> bool:
    """A setting value that is empty (default) or a whole day from 1 to 28."""
    text = value.strip()
    return not text or (text.isdigit() and 1 <= int(text) <= MAX_REMINDER_DAY)


async def reminder_day(db: AsyncSession, user_id: str) -> int:
    raw = (await get_setting(db, user_id, "statement_reminder_day")).strip()
    return int(raw) if raw.isdigit() and 1 <= int(raw) <= MAX_REMINDER_DAY else DEFAULT_REMINDER_DAY


def _has_statement_connector(account: Account) -> bool:
    """An enabled statement connector exists for this account's institution and kind (the generic
    column-mapped CSV has no institution and never counts)."""
    family = (account.institution or "").lower()
    return bool(family) and any(
        c.account_kind.value == account.kind and (c.institution or "").lower() == family
        for c in registry.enabled_statement_connectors(app_settings)
    )


async def statement_reminders(db: AsyncSession, user_id: str, today: dt.date) -> list[Reminder]:
    """Accounts whose statement for the previous month has not been imported yet, from the day of the
    month the user chose (`statement_reminder_day`, default 5). An account is listed when it has an
    enabled statement connector and `reconciled_through` is before the last day of the previous month."""
    day = await reminder_day(db, user_id)
    if today.day < day:
        return []
    first = today.replace(day=1)
    expected = first - dt.timedelta(days=1)
    accounts = (
        (
            await db.execute(
                select(Account)
                .where(Account.user_id == user_id, Account.archived_at.is_(None))
                .order_by(Account.name, Account.id)
            )
        )
        .scalars()
        .all()
    )
    return [
        Reminder(
            account_id=a.id,
            account_name=a.name,
            institution=a.institution,
            account_kind=a.kind,
            expected_through=expected,
            reconciled_through=a.reconciled_through,
            due_since=first.replace(day=day),
            message=f"The statement of {a.name} up to {expected.isoformat()} has not been imported.",
        )
        for a in accounts
        if _has_statement_connector(a) and (a.reconciled_through is None or a.reconciled_through < expected)
    ]


# --- the monthly review --------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Spend:
    total: Decimal = ZERO
    estimated: Decimal = ZERO
    count: int = 0


def _flow(user_id: str, start: dt.date, end: dt.date, *, lines: bool = False) -> list[ColumnElement[bool]]:
    """Conditions of income and spending rows; `lines=True` for queries that join the split parts."""
    return [
        Transaction.user_id == user_id,
        Transaction.date >= start,
        Transaction.date <= end,
        counts_in_flow(lines=lines),
    ]


def _query(start: dt.date, end: dt.date, **extra: str) -> Filter:
    return {"from_date": start.isoformat(), "to_date": end.isoformat(), "counted": "true", **extra}


def _span(month_start: dt.date, elapsed: int | None) -> tuple[dt.date, dt.date]:
    """A month, or only its first `elapsed` days (a running month is compared like with like)."""
    first, last = clock.month_bounds(month_start.year, month_start.month)
    return first, last if elapsed is None else min(first + dt.timedelta(days=elapsed - 1), last)


async def _spend_by_category(
    db: AsyncSession, user_id: str, start: dt.date, end: dt.date
) -> dict[str | None, _Spend]:
    rows = await db.execute(
        select(
            line_category_id(),
            func.coalesce(func.sum(line_spend()), 0),
            func.coalesce(func.sum(case((Transaction.amount_estimated, line_spend()), else_=0)), 0),
            func.count(),
        )
        .select_from(Transaction)
        .outerjoin(TransactionSplit, SPLIT_JOIN)
        .where(*_flow(user_id, start, end, lines=True), is_spending_line())
        .group_by(line_category_id())
    )
    return {cat: _Spend(Decimal(total), Decimal(est), int(n)) for cat, total, est, n in rows.all()}


async def spending_by_category(
    db: AsyncSession, user_id: str, start: dt.date, end: dt.date
) -> dict[str | None, _Spend]:
    """Spending per line category between two dates (the monthly review's figure, any span)."""
    return await _spend_by_category(db, user_id, start, end)


def _compare(current: Decimal, baseline: Decimal, filters: list[Filter]) -> Comparison:
    pct = quantize_to((current - baseline) / baseline * 100, "0.01") if baseline else None
    return Comparison(baseline=baseline, change=current - baseline, change_pct=pct, filters=filters)


def _sum(spends: Sequence[dict[str | None, _Spend]], key: str | None) -> Decimal:
    return sum((s[key].total for s in spends if key in s), ZERO)


async def _top_merchants(db: AsyncSession, user_id: str, start: dt.date, end: dt.date) -> list[MerchantLine]:
    where = [*_flow(user_id, start, end), is_spending_row()]
    rows = (
        await db.execute(
            select(Transaction.merchant, func.sum(spend_amount()).label("total"), func.count(Transaction.id))
            .where(*where)
            .group_by(Transaction.merchant)
            .order_by(func.sum(spend_amount()).desc(), Transaction.merchant)
            .limit(TOP_MERCHANTS)
        )
    ).all()
    out = []
    for merchant, total, count in rows:
        ids = (
            (
                await db.execute(
                    select(Transaction.id)
                    .where(*where, Transaction.merchant == merchant)
                    .order_by(Transaction.date.desc(), Transaction.id.desc())
                    .limit(IDS_MAX)
                )
            )
            .scalars()
            .all()
        )
        out.append(
            MerchantLine(merchant=merchant, spent=Decimal(total), count=int(count), transaction_ids=list(ids))
        )
    return out


async def _unusual(db: AsyncSession, user_id: str, start: dt.date, end: dt.date) -> list[UnusualLine]:
    history = (
        await db.execute(
            select(Transaction.category_id, Transaction.merchant, spend_amount()).where(
                *_flow(user_id, start - relativedelta(months=HISTORY_MONTHS), start - dt.timedelta(days=1)),
                is_spending_row(),
            )
        )
    ).all()
    by_category: dict[str | None, list[Decimal]] = defaultdict(list)
    merchants_seen: set[str] = set()
    for category_id, merchant, amount in history:
        if amount > 0:
            by_category[category_id].append(Decimal(amount))
            merchants_seen.add(merchant.casefold())
    rows = (
        await db.execute(
            select(Transaction, Category.name, spend_amount())
            .outerjoin(Category, Transaction.category_id == Category.id)
            .where(*_flow(user_id, start, end), is_spending_row())
        )
    ).all()
    found: list[UnusualLine] = []
    for txn, category_name, spent in rows:
        amount = Decimal(spent)
        if amount < LARGE_FLOOR:
            continue
        samples = by_category.get(txn.category_id, [])
        baseline = Decimal(median(samples)) if len(samples) >= MIN_SAMPLES else None
        if baseline and amount >= LARGE_FACTOR * baseline:
            rule, factor = "large_for_category", quantize_to(amount / baseline, "0.01")
        elif txn.merchant.casefold() not in merchants_seen and amount >= NEW_MERCHANT_FLOOR:
            rule, baseline, factor = "new_merchant_large", None, None
        else:
            continue
        found.append(
            UnusualLine(
                transaction_id=txn.id,
                date=txn.date,
                merchant=txn.merchant,
                amount=txn.amount,
                currency=txn.currency,
                category_name=category_name,
                estimated=txn.amount_estimated,
                rule=rule,
                baseline=quantize_to(baseline, "0.01") if baseline is not None else None,
                factor=factor,
            )
        )
    found.sort(key=lambda u: (-abs(u.amount), u.transaction_id))
    return found[:UNUSUAL_MAX]


async def unusual_between(db: AsyncSession, user_id: str, start: dt.date, end: dt.date) -> list[UnusualLine]:
    """The monthly review's "unusual" rule over any span (the agent's money signals use the last 14 days)."""
    return await _unusual(db, user_id, start, end)


async def _budgets(db: AsyncSession, user_id: str, start: dt.date, end: dt.date) -> list[BudgetLine]:
    budgets = (
        (
            await db.execute(
                select(Budget)
                .where(Budget.user_id == user_id, Budget.period == "monthly")
                .order_by(Budget.name, Budget.id)
            )
        )
        .scalars()
        .all()
    )
    out = []
    for b in budgets:
        where = [*_flow(user_id, start, end, lines=True), is_spending_line()]
        if b.category_id:
            where.append(line_category_id() == b.category_id)
        spent = Decimal(
            (
                await db.execute(
                    select(func.coalesce(func.sum(line_spend()), 0))
                    .select_from(Transaction)
                    .outerjoin(TransactionSplit, SPLIT_JOIN)
                    .where(*where)
                )
            ).scalar_one()
        )
        pct = quantize_to(spent / b.amount * 100, "0.01") if b.amount else ZERO
        status = "exceeded" if spent > b.amount else "near_limit" if pct >= NEAR_LIMIT_PCT else "ok"
        extra = {"direction": "spending", **({"category_id": b.category_id} if b.category_id else {})}
        out.append(
            BudgetLine(
                budget_id=b.id,
                name=b.name,
                category_id=b.category_id,
                currency=b.currency,
                limit=b.amount,
                spent=spent,
                remaining=max(b.amount - spent, ZERO),
                pct_used=pct,
                status=status,
                filter=_query(start, end, **extra),
            )
        )
    return out


def _line(s: recurring_detection.RecurringSuggestion, ids: list[str], **extra: object) -> SubscriptionLine:
    return SubscriptionLine(
        merchant=s.merchant,
        amount=s.amount,
        currency=s.currency,
        frequency=s.frequency,
        transaction_ids=ids,
        **extra,
    )


async def _subscriptions(
    db: AsyncSession, user_id: str, start: dt.date, end: dt.date, as_of: dt.date
) -> Subscriptions:
    """New, missing and price-changed recurring payments, from the same detection the dashboard uses
    (at least three payments at a regular interval), looked at as of the end of the previous month and
    as of this month's end."""
    rows = list(
        (
            await db.execute(
                select(Transaction)
                .where(
                    Transaction.user_id == user_id,
                    Transaction.date <= end,
                    Transaction.amount < 0,
                    counts_in_flow(),
                )
                .order_by(Transaction.date, Transaction.id)
            )
        )
        .scalars()
        .all()
    )
    before_start = [t for t in rows if t.date < start]
    key = recurring_detection.normalize_merchant
    ids_of: dict[str, list[str]] = defaultdict(list)
    for t in rows:
        ids_of[key(t.merchant)].append(t.id)
    now = {key(s.merchant): s for s in recurring_detection.detect_from_transactions(rows, set())}
    then = {key(s.merchant): s for s in recurring_detection.detect_from_transactions(before_start, set())}
    in_month: dict[str, list[Transaction]] = defaultdict(list)
    for t in rows:
        if t.date >= start:
            in_month[key(t.merchant)].append(t)
    new = [_line(s, ids_of[k][-6:]) for k, s in sorted(now.items()) if k not in then]
    missing, changed = [], []
    for k, s in sorted(then.items()):
        seen = in_month.get(k, [])
        if not seen and s.next_due_date + dt.timedelta(days=MISSING_GRACE_DAYS) <= as_of:
            missing.append(_line(s, ids_of[k][-6:], expected_on=s.next_due_date))
        elif seen:
            latest = max(seen, key=lambda t: (t.date, t.id))
            diff = abs(abs(latest.amount) - s.amount)
            if diff >= PRICE_CHANGE_ABS and s.amount and diff / s.amount * 100 >= PRICE_CHANGE_PCT:
                line = _line(s, ids_of[k][-6:], previous_amount=s.amount)
                changed.append(line.model_copy(update={"amount": abs(latest.amount)}))
    return Subscriptions(new=new, missing=missing, price_changed=changed)


async def _cards(db: AsyncSession, user_id: str) -> list[CardOwedLine]:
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
    out = []
    for card in cards:
        owed = await account_service.card_owed(db, user_id, card)
        out.append(CardOwedLine(account_id=card.id, name=card.name, currency=card.currency, **owed))
    return out


async def _bill_checks(db: AsyncSession, user_id: str, start: dt.date, end: dt.date) -> list[BillCheckLine]:
    rows = (
        await db.execute(
            select(CardStatement, Account.name, Account.currency)
            .join(Account, CardStatement.card_account_id == Account.id)
            .where(
                CardStatement.user_id == user_id,
                CardStatement.bill_date >= start,
                CardStatement.bill_date <= end,
            )
            .order_by(CardStatement.bill_date, CardStatement.id)
        )
    ).all()
    return [
        BillCheckLine(
            statement_id=s.id,
            card_account_id=s.card_account_id,
            card_name=name,
            currency=currency,
            bill_date=s.bill_date,
            amount_due=s.amount_due,
            items_total=s.items_total,
            difference=s.difference,
            status=s.status,
        )
        for s, name, currency in rows
    ]


async def _silent_feeds(db: AsyncSession, user_id: str, as_of: dt.date) -> list[SilentFeedLine]:
    """Accounts that receive live notifications, none for `SILENT_DAYS` days, while a statement
    delivered booked rows dated in that window: the feed may have stopped."""
    window_start = as_of - dt.timedelta(days=SILENT_DAYS)
    last = (
        await db.execute(
            select(Notification.account_id, func.max(Notification.event_at))
            .where(Notification.user_id == user_id, Notification.account_id.is_not(None))
            .group_by(Notification.account_id)
        )
    ).all()
    out = []
    for account_id, last_at in last:
        if last_at.date() >= window_start:
            continue
        account = await db.get(Account, account_id)
        if account is None or account.archived_at is not None:
            continue
        ids = (
            (
                await db.execute(
                    select(Transaction.id)
                    .where(
                        Transaction.user_id == user_id,
                        Transaction.account_id == account_id,
                        Transaction.status == "booked",
                        Transaction.import_batch_id.is_not(None),
                        Transaction.date > window_start,
                        Transaction.date <= as_of,
                    )
                    .order_by(Transaction.date.desc(), Transaction.id.desc())
                    .limit(IDS_MAX)
                )
            )
            .scalars()
            .all()
        )
        if ids:
            out.append(
                SilentFeedLine(
                    account_id=account_id,
                    name=account.name,
                    last_notification_at=last_at,
                    silent_days=(as_of - last_at.date()).days,
                    statement_transaction_ids=list(ids),
                )
            )
    return sorted(out, key=lambda s: (s.name, s.account_id))


async def _count_with_ids(db: AsyncSession, where: list[ColumnElement[bool]], flt: Filter) -> CountWithFilter:
    count = int((await db.execute(select(func.count(Transaction.id)).where(*where))).scalar_one())
    ids = (
        (
            await db.execute(
                select(Transaction.id)
                .where(*where)
                .order_by(Transaction.date.desc(), Transaction.id.desc())
                .limit(IDS_MAX)
            )
        )
        .scalars()
        .all()
    )
    return CountWithFilter(count=count, filter=flt, transaction_ids=list(ids))


async def _notification_count(db: AsyncSession, user_id: str, status: NotificationStatus) -> int:
    return int(
        (
            await db.execute(
                select(func.count(Notification.id)).where(
                    Notification.user_id == user_id, Notification.status == status.value
                )
            )
        ).scalar_one()
    )


async def _data_quality(
    db: AsyncSession, user_id: str, start: dt.date, end: dt.date, today: dt.date, currency: str
) -> DataQuality:
    month = _flow(user_id, start, end)
    uncategorized = await _count_with_ids(
        db, [*month, Transaction.category_id.is_(None)], _query(start, end, uncategorized="true")
    )
    review_where: list[ColumnElement[bool]] = [
        Transaction.user_id == user_id,
        Transaction.needs_review.is_(True),
    ]
    needs_review = await _count_with_ids(db, review_where, {"needs_review": "true", "include_void": "true"})
    expected = min(end, today.replace(day=1) - dt.timedelta(days=1))
    accounts = (
        (await db.execute(select(Account).where(Account.user_id == user_id, Account.archived_at.is_(None))))
        .scalars()
        .all()
    )
    unreconciled = [
        UnreconciledLine(
            account_id=a.id, name=a.name, reconciled_through=a.reconciled_through, expected_through=expected
        )
        for a in sorted(accounts, key=lambda a: (a.name, a.id))
        if _has_statement_connector(a) and (a.reconciled_through is None or a.reconciled_through < expected)
    ]
    batches = int(
        (
            await db.execute(
                select(func.count(ImportBatch.id)).where(
                    ImportBatch.user_id == user_id,
                    ImportBatch.status == BatchStatus.COMMITTED.value,
                    ImportBatch.reconciliation.in_(("mismatch", "gap")),
                )
            )
        ).scalar_one()
    )
    foreign = int(
        (
            await db.execute(
                select(func.count(Transaction.id)).where(*month, Transaction.currency != currency)
            )
        ).scalar_one()
    )
    return DataQuality(
        uncategorized=uncategorized,
        needs_review=needs_review,
        unparsed_notifications=await _notification_count(db, user_id, NotificationStatus.UNPARSED),
        unrouted_notifications=await _notification_count(db, user_id, NotificationStatus.UNROUTED),
        batches_not_balanced=batches,
        unreconciled_accounts=unreconciled,
        foreign_currency_rows=foreign,
    )


async def monthly_review(
    db: AsyncSession, user_id: str, month: dt.date, today: dt.date | None = None
) -> MonthlyReview:
    """The review of the month containing `month` (any day of it). `today` defaults to the user's today;
    for the running month baselines cover the same elapsed days."""
    today = today or await user_today(db, user_id)
    start, end = clock.month_bounds(month.year, month.month)
    if today < start:
        raise Invalid("That month has not started yet")
    as_of = min(today, end)
    in_progress = today <= end
    elapsed = (as_of - start).days + 1 if in_progress else None
    currency = await get_base_currency(db, user_id)

    last_year_start = start - relativedelta(years=1)
    ly_start, ly_end = _span(last_year_start, elapsed)
    trailing = [_span(start - relativedelta(months=n), elapsed) for n in (1, 2, 3)]
    current = await _spend_by_category(db, user_id, start, as_of if in_progress else end)
    last_year = await _spend_by_category(db, user_id, ly_start, ly_end)
    windows = [await _spend_by_category(db, user_id, a, b) for a, b in trailing]
    shown_end = as_of if in_progress else end

    ly_filter = _query(ly_start, ly_end, direction="spending")
    tr_filters = [_query(a, b, direction="spending") for a, b in trailing]
    names = {
        c.id: c.name
        for c in (await db.execute(select(Category).where(Category.user_id == user_id))).scalars()
    }

    def category_line(key: str | None) -> CategoryLine:
        spend = current[key]
        cat = {"category_id": key} if key else {"uncategorized": "true"}
        return CategoryLine(
            category_id=key,
            name=names.get(key, UNCATEGORIZED) if key else UNCATEGORIZED,
            spent=spend.total,
            estimated=spend.estimated,
            count=spend.count,
            filter=_query(start, shown_end, direction="spending", **cat),
            vs_last_year=_compare(
                spend.total,
                _sum([last_year], key),
                [{**ly_filter, **cat}],
            ),
            vs_trailing_3m_avg=_compare(
                spend.total,
                quantize_to(_sum(windows, key) / 3, "0.01"),
                [{**f, **cat} for f in tr_filters],
            ),
        )

    categories = sorted(
        (category_line(k) for k in current),
        key=lambda c: (-c.spent, c.name, c.category_id or ""),
    )
    income_row = (
        await db.execute(
            select(func.coalesce(func.sum(income_amount()), 0), func.count(Transaction.id)).where(
                *_flow(user_id, start, shown_end)
            )
        )
    ).one()
    spending = sum((s.total for s in current.values()), ZERO)
    estimated = sum((s.estimated for s in current.values()), ZERO)
    ly_total = sum((s.total for s in last_year.values()), ZERO)
    trailing_avg = quantize_to(sum((s.total for w in windows for s in w.values()), ZERO) / 3, "0.01")
    totals = Totals(
        income=Decimal(income_row[0]),
        spending=spending,
        net=Decimal(income_row[0]) - spending,
        estimated_spending=estimated,
        transaction_count=int(income_row[1]),
        income_filter=_query(start, shown_end, direction="income"),
        spending_filter=_query(start, shown_end, direction="spending"),
        spending_vs_last_year=_compare(spending, ly_total, [ly_filter]),
        spending_vs_trailing_3m_avg=_compare(spending, trailing_avg, tr_filters),
    )
    return MonthlyReview(
        month=f"{start.year:04d}-{start.month:02d}",
        from_date=start,
        to_date=end,
        as_of=as_of,
        in_progress=in_progress,
        currency=currency,
        totals=totals,
        by_category=categories,
        top_merchants=await _top_merchants(db, user_id, start, shown_end),
        unusual=await _unusual(db, user_id, start, shown_end),
        budgets=await _budgets(db, user_id, start, shown_end),
        subscriptions=await _subscriptions(db, user_id, start, shown_end, as_of),
        card_owed=await _cards(db, user_id),
        bill_checks=await _bill_checks(db, user_id, start, end),
        silent_feeds=await _silent_feeds(db, user_id, as_of),
        data_quality=await _data_quality(db, user_id, start, shown_end, today, currency),
        notes=NOTES,
    )


__all__ = ["monthly_review", "reminder_day", "statement_reminders", "valid_reminder_day"]
