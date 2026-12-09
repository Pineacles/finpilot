"""Weekly recap: the last full week (Monday to Sunday) in one card.

- spending against the week before, and against the weekly share of the budgets when there are any;
- the categories that took most, with their change;
- unusual payments (the monthly review's rule: large for its category, or a large first payment to a
  merchant);
- what is due in the next seven days (subscriptions, tracked recurring bills, saved QR-bills).

Built from the same figures as the rest of the app: spending is `stats.spent_between` (transfers, card
bill settlements and confirmed trips are not spending). Nothing is stored and nothing is sent anywhere."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.money import ZERO, quantize_to
from app.models.categorization import Category
from app.models.planning import Budget
from app.models.user import User
from app.services import cashflow_forecast, review_reports, stats
from app.services.category_averages import monthly_equivalent
from app.services.user_time import user_today

TOP_CATEGORIES = 5
UNUSUAL_MAX = 5
UPCOMING_DAYS = 7
UPCOMING_MAX = 8


def last_full_week(today: date) -> tuple[date, date]:
    """Monday and Sunday of the most recent week that has ended before today."""
    this_monday = today - timedelta(days=today.weekday())
    return this_monday - timedelta(days=7), this_monday - timedelta(days=1)


async def _weekly_budget(db: AsyncSession, user: User, today: date) -> Decimal | None:
    rows = (
        (
            await db.execute(
                select(Budget).where(
                    Budget.user_id == user.id,
                    Budget.currency == user.base_currency,
                    Budget.start_date <= today,
                    (Budget.end_date.is_(None)) | (Budget.end_date >= today),
                )
            )
        )
        .scalars()
        .all()
    )
    if not rows:
        return None
    overall = [b for b in rows if b.category_id is None]
    chosen = overall or rows  # an overall budget already covers the categories
    monthly = sum((monthly_equivalent(b.amount, b.period) for b in chosen), ZERO)
    return quantize_to(monthly * 12 / 52, "0.01")


async def build(db: AsyncSession, user: User) -> dict[str, object]:
    today = await user_today(db, user.id)
    start, end = last_full_week(today)
    prev_start, prev_end = start - timedelta(days=7), start - timedelta(days=1)

    spent = quantize_to(await stats.spent_between(db, user.id, start, end), "0.01")
    previous = quantize_to(await stats.spent_between(db, user.id, prev_start, prev_end), "0.01")
    change = spent - previous
    change_pct = quantize_to(change / previous * 100, "0.1") if previous > 0 else None

    weekly = await _weekly_budget(db, user, today)
    budget = (
        {
            "weekly_share": weekly,
            "used_pct": quantize_to(spent / weekly * 100, "0.1"),
            "over": spent > weekly,
        }
        if weekly
        else None
    )

    now = await review_reports.spending_by_category(db, user.id, start, end)
    before = await review_reports.spending_by_category(db, user.id, prev_start, prev_end)
    names = {
        c.id: c.name
        for c in (await db.execute(select(Category).where(Category.user_id == user.id))).scalars().all()
    }
    ranked = sorted(now.items(), key=lambda kv: (-kv[1].total, str(kv[0])))[:TOP_CATEGORIES]
    top = [
        {
            "category_id": cid,
            "name": names.get(cid, "Uncategorised") if cid else "Uncategorised",
            "spent": quantize_to(s.total, "0.01"),
            "previous": quantize_to(before[cid].total if cid in before else ZERO, "0.01"),
            "change": quantize_to(s.total - (before[cid].total if cid in before else ZERO), "0.01"),
        }
        for cid, s in ranked
        if s.total > 0
    ]

    unusual = [
        {
            "transaction_id": u.transaction_id,
            "date": u.date,
            "merchant": u.merchant,
            "amount": u.amount,
            "category_name": u.category_name,
            "reason": u.rule,
        }
        for u in (await review_reports.unusual_between(db, user.id, start, end))[:UNUSUAL_MAX]
    ]

    forecast = await cashflow_forecast.build(db, user, 30)
    horizon = today + timedelta(days=UPCOMING_DAYS)
    upcoming = [
        {"date": e["date"], "label": e["label"], "amount": e["amount"], "kind": e["kind"]}
        for e in forecast["events"]  # type: ignore[attr-defined]
        if e["kind"] != "income" and e["date"] <= horizon
    ][:UPCOMING_MAX]

    return {
        "currency": user.base_currency,
        "week_start": start,
        "week_end": end,
        "spent": spent,
        "previous_spent": previous,
        "change": change,
        "change_pct": change_pct,
        "budget": budget,
        "top_categories": top,
        "unusual": unusual,
        "upcoming": upcoming,
        "upcoming_days": UPCOMING_DAYS,
        "empty": spent == 0 and previous == 0,
    }
