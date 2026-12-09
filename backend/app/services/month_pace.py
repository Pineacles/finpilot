"""A fair pace for the running month: spending so far against the same day of the month before and
against the average of the last three full months at the same day. A straight-line projection is
misleading because rent and other fixed costs land early; comparing like with like is not.

The figures are `stats.spent_between` (the one spending rule: booked and pending, transfers and income
categories left out)."""

from __future__ import annotations

import calendar
from datetime import date, timedelta
from decimal import Decimal

from dateutil.relativedelta import relativedelta
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.money import ZERO, quantize_to
from app.schemas.stats import MonthPace, PaceMonth
from app.services.stats import spent_between
from app.services.user_time import user_today

USUAL_MONTHS = 3


def _through_day(first: date, day: int) -> date:
    """The `day`th of the month starting `first`, or its last day when the month is shorter."""
    return first + timedelta(days=min(day, calendar.monthrange(first.year, first.month)[1]) - 1)


async def month_pace(db: AsyncSession, user_id: str) -> MonthPace:
    today = await user_today(db, user_id)
    first = today.replace(day=1)
    spent = await spent_between(db, user_id, first, today)

    prev_first = first - relativedelta(months=1)
    previous = await spent_between(db, user_id, prev_first, _through_day(prev_first, today.day))

    # The usual: the average of up to three full months before this one, each counted up to the same day;
    # a month with no spending at all (before the first import) is not a month of zero, it is left out.
    usual_parts: list[Decimal] = []
    for back in range(1, USUAL_MONTHS + 1):
        start = first - relativedelta(months=back)
        whole = await spent_between(db, user_id, start, start + relativedelta(months=1) - timedelta(days=1))
        if whole > 0:
            usual_parts.append(await spent_between(db, user_id, start, _through_day(start, today.day)))
    usual = quantize_to(sum(usual_parts, ZERO) / len(usual_parts), "0.01") if usual_parts else None

    return MonthPace(
        month=f"{first.year:04d}-{first.month:02d}",
        day=today.day,
        spent=spent,
        previous=PaceMonth(month=f"{prev_first.year:04d}-{prev_first.month:02d}", spent=previous)
        if previous > 0 or usual_parts
        else None,
        usual=usual,
        usual_months=len(usual_parts),
        vs_previous=quantize_to(spent - previous, "0.01") if previous > 0 else None,
        vs_usual=quantize_to(spent - usual, "0.01") if usual is not None else None,
    )
