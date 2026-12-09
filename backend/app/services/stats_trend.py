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
from app.services import paid_in
from app.services.stats import SPLIT_JOIN, counts_in_flow, is_spending_line, line_category_id, line_spend
from app.services.user_time import get_base_currency, user_today

MAX_MONTHS = 60
MAX_DAYS = 3650  # ten years; the longest range the charts ask for is "all"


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
                is_spending_line(),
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


DAILY_MAX_DAYS = 730  # up to about two years the series has one point per day
BUCKET_DAYS = 7  # beyond that, one bucket per week


def _downsample(points: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Weekly buckets that keep the lowest day, the highest day and the closing day of each bucket
    (and so every trough and peak), then drop duplicates. Drawn with straight lines between them."""
    keep: set[int] = {0, len(points) - 1}
    for lo in range(0, len(points), BUCKET_DAYS):
        idx = range(lo, min(lo + BUCKET_DAYS, len(points)))
        keep.add(min(idx, key=lambda i: points[i]["net_worth"]))
        keep.add(max(idx, key=lambda i: points[i]["net_worth"]))
        keep.add(idx[-1])
    return [points[i] for i in sorted(keep)]


async def net_worth_series(db: AsyncSession, user_id: str, days: int) -> dict[str, Any]:
    """Net worth for every day of the last `days` days, today included (closing balance of the day).

    Bank, card and cash move with each ledger row, so the line is a true step: it drops with every
    payment, jumps on payday and stays flat on days without a row. The sum is anchored on
    `opening_balance` plus every non-void row up to the day, as the dashboard figure is. The
    portfolio is the last whole-portfolio snapshot on or before the day (0 before the first one).

    A row moves the balance on its booking date, the day the bank statement shows it; card purchases
    keep an earlier purchase `date`, which the bank balance never saw. Pending rows have no booking
    date and move on their own `date`. Rows are counted here exactly as in `overview` (non-void).

    From `DAILY_MAX_DAYS` on the series is weekly, keeping each bucket's lowest and highest day.
    The first point is the first day with any data inside the range, so a long range does not start
    with years of flat nothing."""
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
    moved_on = func.coalesce(Transaction.booking_date, Transaction.date)
    daily = await db.execute(
        select(Transaction.account_id, moved_on, func.sum(Transaction.amount))
        .where(
            Transaction.user_id == user_id,
            Transaction.account_id.in_(kind_of),
            Transaction.status != TransactionStatus.VOID.value,
        )
        .group_by(Transaction.account_id, moved_on)
    )
    by_day: dict[dt.date, dict[str, Decimal]] = defaultdict(
        lambda: {"bank": ZERO, "card": ZERO, "cash": ZERO}
    )
    for account_id, day, total in daily.all():
        by_day[day][kind_of[account_id]] += to_decimal(total)
    running = {"bank": ZERO, "card": ZERO, "cash": ZERO}
    for a in accounts:
        running[a.kind] += a.opening_balance or ZERO

    first_data = min([*by_day, *snap_dates], default=today)
    start = min(max(since, first_data), today)

    # Everything before the first shown day folds into the starting balances.
    for day in sorted(k for k in by_day if k < start):
        for kind, amount in by_day[day].items():
            running[kind] += amount
    portfolio = ZERO
    snap_index = 0
    while snap_index < len(all_snaps) and all_snaps[snap_index].snapshot_date <= start:
        portfolio = all_snaps[snap_index].total_value
        snap_index += 1

    held_tracks = list((await paid_in.tracks(db, user_id)).values())
    points: list[dict[str, Any]] = []
    day = start
    while day <= today:
        for kind, amount in by_day.get(day, {}).items():
            running[kind] += amount
        while snap_index < len(all_snaps) and all_snaps[snap_index].snapshot_date <= day:
            portfolio = all_snaps[snap_index].total_value
            snap_index += 1
        held = sum((t.value_on(day) for t in held_tracks), ZERO)
        points.append(
            {
                "date": day.isoformat(),
                "net_worth": portfolio + running["bank"] + running["cash"] + running["card"] + held,
                "held": held,
                "portfolio": portfolio,
                "bank": running["bank"],
                "cash": running["cash"],
                "card": running["card"],
            }
        )
        day += dt.timedelta(days=1)
    weekly = days > DAILY_MAX_DAYS
    return {
        "currency": await get_base_currency(db, user_id),
        "first_snapshot": snap_dates[0].isoformat() if snap_dates else None,
        "resolution": "weekly" if weekly else "daily",
        "points": _downsample(points) if weekly else points,
    }
