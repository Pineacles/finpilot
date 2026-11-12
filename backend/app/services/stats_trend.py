"""Statistics over time: spending per month by category, and net worth.

Spending uses the same rules as every other total (`stats.counts_in_flow`, `stats.spend_amount`):
transfers and card bill settlements are left out, a card purchase counts on the day it was made,
refunds reduce spending, and pending rows count and are reported separately.

Net worth = the portfolio (daily snapshots, which include broker cash) + the balance of every bank,
cash and card account on that date (`opening_balance` + all non-void rows up to the date, the same
anchor-aware sum the dashboard shows today). A card holds a debt, so its balance is negative.
"""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from decimal import Decimal
from typing import Any

from dateutil.relativedelta import relativedelta
from sqlalchemy import and_, case, extract, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.errors import Invalid
from app.core.money import ZERO, to_decimal
from app.models.account import Account
from app.models.categorization import Category
from app.models.enums import TransactionStatus
from app.models.ledger import Transaction, TransactionSplit
from app.models.portfolio import PortfolioSnapshot
from app.services.stats import SPLIT_JOIN, counts_in_flow, is_spending_row, line_category_id, line_spend
from app.services.user_time import get_base_currency, user_today

MAX_MONTHS = 60
MAX_DAYS = 3650


def _month_label(year: int, month: int) -> str:
    return f"{year:04d}-{month:02d}"


async def spending_by_month(
    db: AsyncSession, user_id: str, months: int, *, level: str = "category"
) -> dict[str, Any]:
    """Spending of the last `months` months (the running one included) split by category.

    `level` is `category` (the category a row carries) or `parent` (sub-categories rolled up into
    their parent)."""
    if not 1 <= months <= MAX_MONTHS:
        raise Invalid(f"months must be between 1 and {MAX_MONTHS}")
    if level not in ("category", "parent"):
        raise Invalid("level must be category or parent")
    today = await user_today(db, user_id)
    this_month = today.replace(day=1)
    start = this_month - relativedelta(months=months - 1)

    cat = aliased(Category)
    parent = aliased(Category)
    shown: Any
    name: Any
    hue: Any
    if level == "parent":
        shown = case((parent.id.is_not(None), parent.id), else_=cat.id)
        name = case((parent.id.is_not(None), parent.name), else_=cat.name)
        hue = case((parent.id.is_not(None), parent.color_index), else_=cat.color_index)
    else:
        shown, name, hue = cat.id, cat.name, cat.color_index
    pending_part = func.coalesce(
        func.sum(case((Transaction.status == TransactionStatus.PENDING.value, line_spend()), else_=0)), 0
    )
    rows = await db.execute(
        select(
            extract("year", Transaction.date).label("year"),
            extract("month", Transaction.date).label("month"),
            shown.label("category_id"),
            name.label("name"),
            hue.label("color_index"),
            func.coalesce(func.sum(line_spend()), 0).label("total"),
            pending_part.label("pending"),
        )
        .select_from(Transaction)
        .outerjoin(TransactionSplit, SPLIT_JOIN)
        .outerjoin(cat, line_category_id() == cat.id)
        .outerjoin(parent, cat.parent_id == parent.id)
        .where(
            and_(
                Transaction.user_id == user_id,
                counts_in_flow(lines=True),
                is_spending_row(),
                Transaction.date >= start,
                Transaction.date <= today.replace(day=1) + relativedelta(months=1, days=-1),
            )
        )
        .group_by("year", "month", shown, name, hue)
    )
    by_month: dict[str, list[dict[str, Any]]] = defaultdict(list)
    legend: dict[str | None, dict[str, Any]] = {}
    for r in rows.all():
        entry = {
            "category_id": r.category_id,
            "name": r.name or "Uncategorized",
            "color_index": r.color_index,
            "total": to_decimal(r.total),
            "pending": to_decimal(r.pending),
        }
        by_month[_month_label(int(r.year), int(r.month))].append(entry)
        seen = legend.setdefault(
            r.category_id,
            {
                "category_id": r.category_id,
                "name": entry["name"],
                "color_index": r.color_index,
                "total": ZERO,
            },
        )
        seen["total"] += entry["total"]

    out = []
    for k in range(months):
        day = start + relativedelta(months=k)
        label = _month_label(day.year, day.month)
        cats = sorted(by_month.get(label, []), key=lambda c: (-c["total"], c["name"]))
        out.append(
            {
                "month": label,
                "running": day == this_month,
                "total": sum((c["total"] for c in cats), ZERO),
                "pending": sum((c["pending"] for c in cats), ZERO),
                "categories": cats,
            }
        )
    return {
        "currency": await get_base_currency(db, user_id),
        "level": level,
        "months": out,
        "legend": sorted(legend.values(), key=lambda c: (-c["total"], c["name"])),
    }


def _month_ends(start: dt.date, today: dt.date) -> list[dt.date]:
    found = []
    day = start.replace(day=1) + relativedelta(months=1, days=-1)
    while day < today:
        found.append(day)
        day = (day + dt.timedelta(days=1)) + relativedelta(months=1, days=-1)
    return found


async def net_worth_series(db: AsyncSession, user_id: str, days: int) -> dict[str, Any]:
    """Net worth on each snapshot date of the last `days` days (and today). Without any snapshot
    (no portfolio) the points are month ends plus today, from the ledger alone."""
    if not 1 <= days <= MAX_DAYS:
        raise Invalid(f"days must be between 1 and {MAX_DAYS}")
    today = await user_today(db, user_id)
    since = today - dt.timedelta(days=days)

    all_snaps = (
        (
            await db.execute(
                select(PortfolioSnapshot)
                .where(PortfolioSnapshot.user_id == user_id, PortfolioSnapshot.account_id.is_(None))
                .order_by(PortfolioSnapshot.snapshot_date)
            )
        )
        .scalars()
        .all()
    )
    snap_dates = [s.snapshot_date for s in all_snaps]
    wanted = [d for d in snap_dates if since <= d <= today] or _month_ends(since, today)
    dates = sorted({*wanted, today})

    accounts = (
        (
            await db.execute(
                select(Account).where(Account.user_id == user_id, Account.kind.in_(("bank", "card", "cash")))
            )
        )
        .scalars()
        .all()
    )
    kind_of = {a.id: a.kind for a in accounts}
    daily = await db.execute(
        select(Transaction.account_id, Transaction.date, func.sum(Transaction.amount))
        .where(
            Transaction.user_id == user_id,
            Transaction.account_id.in_(kind_of),
            Transaction.status != TransactionStatus.VOID.value,
        )
        .group_by(Transaction.account_id, Transaction.date)
        .order_by(Transaction.date)
    )
    moves: list[tuple[dt.date, str, Decimal]] = [(d, kind_of[a], to_decimal(s)) for a, d, s in daily.all()]
    running = {"bank": ZERO, "card": ZERO, "cash": ZERO}
    for a in accounts:
        running[a.kind] += a.opening_balance or ZERO

    points = []
    cursor = 0
    snap_index = 0
    portfolio = ZERO
    for day in dates:
        while cursor < len(moves) and moves[cursor][0] <= day:
            running[moves[cursor][1]] += moves[cursor][2]
            cursor += 1
        while snap_index < len(all_snaps) and all_snaps[snap_index].snapshot_date <= day:
            portfolio = all_snaps[snap_index].total_value
            snap_index += 1
        points.append(
            {
                "date": day.isoformat(),
                "net_worth": portfolio + running["bank"] + running["cash"] + running["card"],
                "portfolio": portfolio,
                "bank": running["bank"],
                "cash": running["cash"],
                "card": running["card"],
            }
        )
    return {
        "currency": await get_base_currency(db, user_id),
        "first_snapshot": snap_dates[0].isoformat() if snap_dates else None,
        "points": points,
    }
