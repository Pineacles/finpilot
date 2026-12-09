"""Average spending (or income) per category over the last full calendar months.

One definition of "spending": the helpers of `app.services.stats` (`counts_in_flow`, `line_spend`,
`line_income`, `SPLIT_JOIN`), the same ones the dashboard, the budgets and the agent summary use.
Transfers, settlements and void rows are out, a split transaction counts through its allocations,
a refund on a card reduces spending, pending rows count on their event date, and rows of a trip
count only when the trip is set to count in averages.

The window is the last `months` FULL months before the user's current month. The running month is
reported beside it (`current_month`) and never enters an average. A month before the user's first
counted row is not a month without spending, so it is left out of the average and median
(`months_counted`, and `null` in the series).

A category with children reports its own lines (`own`) and a rolled-up `total` (own plus every
descendant). Budgets count a category's own lines only, so the budget marker compares with `own`.
"""

from __future__ import annotations

import datetime as dt
import math
import statistics
from collections import defaultdict
from collections.abc import Iterable
from decimal import Decimal
from typing import Literal

from dateutil.relativedelta import relativedelta
from sqlalchemy import and_, extract, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Invalid, NotFound
from app.core.money import ZERO, quantize_to, to_decimal
from app.models.categorization import Category
from app.models.ledger import Transaction, TransactionSplit
from app.models.planning import Budget
from app.schemas.category_averages import (
    AverageFigures,
    CategoryAverage,
    CategoryAveragesResponse,
    CategoryBudget,
    CategoryChild,
    CategoryDetailCategory,
    CategoryDetailResponse,
    CategoryMerchant,
    CategoryMonth,
)
from app.services import budget_service
from app.services.stats import (
    SPLIT_JOIN,
    counts_in_flow,
    is_spending_line,
    line_category_id,
    line_income,
    line_spend,
)
from app.services.user_time import get_base_currency, user_today

Kind = Literal["expense", "income"]
MAX_MONTHS = 24
DEFAULT_MONTHS = 6
TOP_MERCHANTS = 8
_TWO_PLACES = "0.01"


def _month_label(day: dt.date) -> str:
    return f"{day.year:04d}-{day.month:02d}"


def suggest_budget(median_month: Decimal) -> Decimal | None:
    """The median month rounded UP to a step of 5 (under 100), 10 (under 500) or 50 (above)."""
    if median_month <= 0:
        return None
    step = 5 if median_month < 100 else 10 if median_month < 500 else 50
    return Decimal(math.ceil(median_month / step) * step)


def monthly_equivalent(amount: Decimal, period: str) -> Decimal:
    """A budget of any period as an amount per month."""
    if period == "weekly":
        return quantize_to(amount * 52 / 12, _TWO_PLACES)
    if period == "yearly":
        return quantize_to(amount / 12, _TWO_PLACES)
    return amount


class _Matrix:
    """Per category: one amount per full month plus the running month (last slot), and payments."""

    def __init__(self, slots: int) -> None:
        self.slots = slots
        self.amounts: dict[str | None, list[Decimal]] = defaultdict(lambda: [ZERO] * slots)
        self.payments: dict[str | None, int] = defaultdict(int)


class Window:
    def __init__(self, months: int, today: dt.date, first_row: dt.date | None) -> None:
        self.months = months
        self.running = today.replace(day=1)
        self.start = self.running - relativedelta(months=months)
        self.end = self.running + relativedelta(months=1) - dt.timedelta(days=1)
        self.labels = [_month_label(self.start + relativedelta(months=k)) for k in range(months)]
        # first full month that has data behind it; `months` means none (all data is this month)
        if first_row is None or first_row >= self.running:
            self.first_index = months
        elif first_row <= self.start:
            self.first_index = 0
        else:
            self.first_index = (first_row.year - self.start.year) * 12 + first_row.month - self.start.month

    @property
    def months_counted(self) -> int:
        return self.months - self.first_index

    def slot(self, year: int, month: int) -> int:
        return (year - self.start.year) * 12 + month - self.start.month


def _check_months(months: int) -> None:
    if not 1 <= months <= MAX_MONTHS:
        raise Invalid(f"months must be between 1 and {MAX_MONTHS}")


async def _window(db: AsyncSession, user_id: str, months: int) -> Window:
    _check_months(months)
    today = await user_today(db, user_id)
    first_row = (
        await db.execute(
            select(func.min(Transaction.date))
            .select_from(Transaction)
            .outerjoin(TransactionSplit, SPLIT_JOIN)
            .where(Transaction.user_id == user_id, counts_in_flow(lines=True))
        )
    ).scalar()
    return Window(months, today, first_row)


async def _matrix(db: AsyncSession, user_id: str, kind: Kind, win: Window) -> _Matrix:
    amount = line_spend() if kind == "expense" else line_income()
    direction = is_spending_line() if kind == "expense" else amount > 0
    rows = await db.execute(
        select(
            line_category_id().label("category_id"),
            extract("year", Transaction.date).label("year"),
            extract("month", Transaction.date).label("month"),
            func.coalesce(func.sum(amount), 0).label("total"),
            func.count(func.distinct(Transaction.id)).label("payments"),
        )
        .select_from(Transaction)
        .outerjoin(TransactionSplit, SPLIT_JOIN)
        .where(
            and_(
                Transaction.user_id == user_id,
                counts_in_flow(lines=True),
                direction,
                Transaction.date >= win.start,
                Transaction.date <= win.end,
            )
        )
        .group_by(line_category_id(), "year", "month")
    )
    matrix = _Matrix(win.months + 1)
    for r in rows.all():
        slot = win.slot(int(r.year), int(r.month))
        matrix.amounts[r.category_id][slot] += to_decimal(r.total)
        if slot < win.months:  # payments are those of the full months
            matrix.payments[r.category_id] += int(r.payments)
    return matrix


def _figures(values: list[Decimal], payments: int, win: Window) -> AverageFigures:
    """`values` has `months + 1` entries: the full months, then the running one."""
    counted = values[win.first_index : win.months]
    series: list[Decimal | None] = [None] * win.first_index + [quantize_to(v, _TWO_PLACES) for v in counted]
    if counted:
        average = quantize_to(sum(counted, ZERO) / len(counted), _TWO_PLACES)
        median = quantize_to(statistics.median(counted), _TWO_PLACES)
        low, high = min(counted), max(counted)
        last = counted[-1]
    else:
        average = median = low = high = last = ZERO
    return AverageFigures(
        monthly_average=average,
        median_month=median,
        min_month=quantize_to(low, _TWO_PLACES),
        max_month=quantize_to(high, _TWO_PLACES),
        last_month=quantize_to(last, _TWO_PLACES),
        current_month=quantize_to(values[win.months], _TWO_PLACES),
        period_total=quantize_to(sum(counted, ZERO), _TWO_PLACES),
        payments=payments,
        series=series,
    )


def _sum_slots(parts: Iterable[list[Decimal]], slots: int) -> list[Decimal]:
    out = [ZERO] * slots
    for part in parts:
        for i, v in enumerate(part):
            out[i] += v
    return out


async def _budgets_by_category(db: AsyncSession, user_id: str, today: dt.date) -> dict[str, list[Budget]]:
    rows = (
        (
            await db.execute(
                select(Budget).where(
                    Budget.user_id == user_id,
                    Budget.category_id.is_not(None),
                    (Budget.end_date.is_(None)) | (Budget.end_date >= today),
                )
            )
        )
        .scalars()
        .all()
    )
    out: dict[str, list[Budget]] = defaultdict(list)
    for b in rows:
        if b.category_id:
            out[b.category_id].append(b)
    return out


def _budget_for(budgets: list[Budget], own: AverageFigures) -> CategoryBudget | None:
    if not budgets:
        return None
    monthly = sum((monthly_equivalent(b.amount, b.period) for b in budgets), ZERO)
    amount = sum((b.amount for b in budgets), ZERO) if len({b.period for b in budgets}) == 1 else monthly
    period = budgets[0].period if len({b.period for b in budgets}) == 1 else "monthly"
    average = own.monthly_average
    state: Literal["under", "over", "on"] = (
        "on" if average == monthly else "over" if average > monthly else "under"
    )
    return CategoryBudget(amount=amount, period=period, monthly=monthly, own_average=average, state=state)


def _tree(
    categories: dict[str, Category], matrix: _Matrix
) -> tuple[list[str | None], dict[str | None, list[str]], dict[str | None, str | None]]:
    """Roots (categories with activity or a descendant with activity), children by parent."""
    active = {cid for cid in matrix.amounts if cid is not None and cid in categories}
    parent_of: dict[str | None, str | None] = {cid: categories[cid].parent_id for cid in categories}
    shown: set[str] = set()
    for cid in active:
        node: str | None = cid
        seen: set[str] = set()
        while node is not None and node in categories and node not in seen:
            shown.add(node)
            seen.add(node)
            node = parent_of.get(node)
    children: dict[str | None, list[str]] = defaultdict(list)
    roots: list[str | None] = []
    for cid in shown:
        parent = parent_of.get(cid)
        if parent is not None and parent in shown:
            children[parent].append(cid)
        else:
            roots.append(cid)
    if None in matrix.amounts:
        roots.append(None)  # uncategorized
    return roots, children, parent_of


async def category_averages(
    db: AsyncSession, user_id: str, *, months: int = DEFAULT_MONTHS, kind: Kind = "expense"
) -> CategoryAveragesResponse:
    win = await _window(db, user_id, months)
    matrix = await _matrix(db, user_id, kind, win)
    categories = {
        c.id: c
        for c in (await db.execute(select(Category).where(Category.user_id == user_id))).scalars().all()
    }
    budgets = await _budgets_by_category(db, user_id, win.running) if kind == "expense" else {}
    roots, children, _ = _tree(categories, matrix)

    all_slots = _sum_slots(matrix.amounts.values(), win.months + 1)
    total = _figures(all_slots, sum(matrix.payments.values()), win)
    total_base = total.period_total

    def rolled(cid: str | None) -> tuple[list[Decimal], int]:
        slots = list(matrix.amounts[cid]) if cid in matrix.amounts else [ZERO] * (win.months + 1)
        payments = matrix.payments.get(cid, 0)
        for child in children.get(cid, []) if cid else []:
            c_slots, c_pay = rolled(child)
            slots = [a + b for a, b in zip(slots, c_slots, strict=True)]
            payments += c_pay
        return slots, payments

    def build(cid: str | None) -> CategoryAverage:
        cat = categories.get(cid) if cid else None
        own_slots = matrix.amounts[cid] if cid in matrix.amounts else [ZERO] * (win.months + 1)
        own = _figures(own_slots, matrix.payments.get(cid, 0), win)
        slots, payments = rolled(cid)
        whole = own if not children.get(cid) else _figures(slots, payments, win)
        kids = sorted((build(k) for k in children.get(cid, [])), key=_rank) if cid else []
        share = quantize_to(whole.period_total / total_base * 100, _TWO_PLACES) if total_base > 0 else ZERO
        return CategoryAverage(
            category_id=cid,
            name=cat.name if cat else "Uncategorized",
            type=cat.type if cat else None,
            parent_id=cat.parent_id if cat else None,
            color=cat.color if cat else None,
            color_index=cat.color_index if cat else None,
            icon=cat.icon if cat else None,
            own=own,
            total=whole,
            share=share,
            budget=_budget_for(budgets.get(cid, []), own) if cid else None,
            suggested_budget=suggest_budget(whole.median_month) if kind == "expense" else None,
            own_suggested_budget=suggest_budget(own.median_month) if kind == "expense" else None,
            children=kids,
        )

    rows = sorted((build(r) for r in roots), key=_rank)
    return CategoryAveragesResponse(
        currency=await get_base_currency(db, user_id),
        kind=kind,
        months=months,
        months_counted=win.months_counted,
        window_start=win.labels[0],
        window_end=win.labels[-1],
        current_month=_month_label(win.running),
        month_labels=win.labels,
        total=total,
        categories=rows,
    )


def _rank(row: CategoryAverage) -> tuple[Decimal, str]:
    return (-row.total.monthly_average, row.name.lower())


async def category_detail(
    db: AsyncSession, user_id: str, category_id: str, *, months: int = 12
) -> CategoryDetailResponse:
    """One category for its page: this month, last month, the average, a bar per month, the
    receivers it was paid to and its children, over the same definition as `category_averages`."""
    category = (
        await db.execute(select(Category).where(Category.id == category_id, Category.user_id == user_id))
    ).scalar_one_or_none()
    if category is None:
        raise NotFound("Category not found")
    kind: Kind = "income" if category.type == "income" else "expense"
    win = await _window(db, user_id, months)
    matrix = await _matrix(db, user_id, kind, win)
    categories = {
        c.id: c
        for c in (await db.execute(select(Category).where(Category.user_id == user_id))).scalars().all()
    }
    kids_of: dict[str, list[str]] = defaultdict(list)
    for c in categories.values():
        if c.parent_id:
            kids_of[c.parent_id].append(c.id)

    def subtree(cid: str) -> list[str]:
        out, stack, seen = [], [cid], set()
        while stack:
            node = stack.pop()
            if node in seen:
                continue
            seen.add(node)
            out.append(node)
            stack.extend(kids_of.get(node, []))
        return out

    def slots_of(ids: Iterable[str]) -> tuple[list[Decimal], int]:
        parts = [matrix.amounts[i] for i in ids if i in matrix.amounts]
        return _sum_slots(parts, win.months + 1), sum(matrix.payments.get(i, 0) for i in ids)

    ids = subtree(category_id)
    slots, payments = slots_of(ids)
    figures = _figures(slots, payments, win)

    months_list = [
        CategoryMonth(month=label, total=quantize_to(slots[i], _TWO_PLACES), running=False)
        for i, label in enumerate(win.labels)
    ]
    months_list.append(
        CategoryMonth(
            month=_month_label(win.running), total=quantize_to(slots[win.months], _TWO_PLACES), running=True
        )
    )

    amount = line_spend() if kind == "expense" else line_income()
    direction = is_spending_line() if kind == "expense" else amount > 0
    merchant_rows = await db.execute(
        select(
            Transaction.merchant,
            func.coalesce(func.sum(amount), 0).label("total"),
            func.count(func.distinct(Transaction.id)).label("payments"),
        )
        .select_from(Transaction)
        .outerjoin(TransactionSplit, SPLIT_JOIN)
        .where(
            and_(
                Transaction.user_id == user_id,
                counts_in_flow(lines=True),
                direction,
                line_category_id().in_(ids),
                Transaction.date >= win.start,
                Transaction.date < win.running,
            )
        )
        .group_by(Transaction.merchant)
        .order_by(func.sum(amount).desc(), Transaction.merchant)
        .limit(TOP_MERCHANTS)
    )
    merchants = [
        CategoryMerchant(
            merchant=r.merchant or "Unknown", total=to_decimal(r.total), payments=int(r.payments)
        )
        for r in merchant_rows.all()
        if to_decimal(r.total) > 0
    ]

    children: list[CategoryChild] = []
    for child_id in kids_of.get(category_id, []):
        c_slots, c_pay = slots_of(subtree(child_id))
        if not any(c_slots) and not c_pay:
            continue
        c_fig = _figures(c_slots, c_pay, win)
        children.append(
            CategoryChild(
                category_id=child_id,
                name=categories[child_id].name,
                color_index=categories[child_id].color_index,
                total_in_period=c_fig.period_total,
                this_month=c_fig.current_month,
                monthly_average=c_fig.monthly_average,
            )
        )
    children.sort(key=lambda c: (-c.total_in_period, c.name.lower()))

    own_slots = matrix.amounts[category_id] if category_id in matrix.amounts else [ZERO] * (win.months + 1)
    parent = categories.get(category.parent_id) if category.parent_id else None
    budgets = [b for b in await budget_service.list_budgets(db, user_id) if b.category_id == category_id]
    return CategoryDetailResponse(
        currency=await get_base_currency(db, user_id),
        kind=kind,
        category=CategoryDetailCategory(
            id=category.id,
            name=category.name,
            type=category.type,
            icon=category.icon,
            color=category.color,
            color_index=category.color_index,
            parent_id=category.parent_id,
            parent_name=parent.name if parent else None,
        ),
        months=months,
        this_month=figures.current_month,
        last_month=figures.last_month,
        monthly_average=figures.monthly_average,
        median_month=figures.median_month,
        period_total=figures.period_total,
        payments=figures.payments,
        months_list=months_list,
        top_merchants=merchants,
        children=children,
        own_this_month=quantize_to(own_slots[win.months], _TWO_PLACES),
        budgets=budgets,
        suggested_budget=suggest_budget(figures.median_month) if kind == "expense" else None,
    )
