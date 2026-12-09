"""Spending per merchant over the last months (the running month included).

Same definition of spending as the statistics page (`stats.counts_in_flow`, `stats.line_spend`,
`stats.is_spending_line`): transfers, settlements and void rows are out, a split transaction counts
through its allocations, refunds on a card reduce spending, and money out under an income category
is not spending.
"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from dateutil.relativedelta import relativedelta
from sqlalchemy import and_, extract, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Invalid
from app.core.money import ZERO, quantize_to, to_decimal
from app.models.ledger import Transaction, TransactionSplit
from app.schemas.merchant_stats import MerchantSpending, MerchantSpendingResponse
from app.services.stats import SPLIT_JOIN, counts_in_flow, is_spending_line, line_spend
from app.services.user_time import get_base_currency, user_today

MAX_MONTHS = 60
UNKNOWN = "Unknown"
_TWO = "0.01"


async def spending_by_merchant(
    db: AsyncSession, user_id: str, months: int, *, limit: int = 50
) -> MerchantSpendingResponse:
    if not 1 <= months <= MAX_MONTHS:
        raise Invalid(f"months must be between 1 and {MAX_MONTHS}")
    today = await user_today(db, user_id)
    running = today.replace(day=1)
    start = running - relativedelta(months=months - 1)
    end = running + relativedelta(months=1, days=-1)
    labels = [f"{(start + relativedelta(months=k)).strftime('%Y-%m')}" for k in range(months)]

    rows = await db.execute(
        select(
            Transaction.merchant,
            extract("year", Transaction.date).label("year"),
            extract("month", Transaction.date).label("month"),
            func.coalesce(func.sum(line_spend()), 0).label("total"),
            func.count(func.distinct(Transaction.id)).label("payments"),
        )
        .select_from(Transaction)
        .outerjoin(TransactionSplit, SPLIT_JOIN)
        .where(
            and_(
                Transaction.user_id == user_id,
                counts_in_flow(lines=True),
                is_spending_line(),
                Transaction.date >= start,
                Transaction.date <= end,
            )
        )
        .group_by(Transaction.merchant, "year", "month")
    )
    series: dict[str, list[Decimal]] = defaultdict(lambda: [ZERO] * months)
    payments: dict[str, int] = defaultdict(int)
    for r in rows.all():
        name = (r.merchant or "").strip() or UNKNOWN
        slot = (int(r.year) - start.year) * 12 + int(r.month) - start.month
        series[name][slot] += to_decimal(r.total)
        payments[name] += int(r.payments)

    totals = {name: sum(values, ZERO) for name, values in series.items()}
    whole = sum(totals.values(), ZERO)
    ranked = sorted((n for n in totals if totals[n] > 0), key=lambda n: (-totals[n], n.lower()))
    merchants = [
        MerchantSpending(
            merchant=name,
            total=quantize_to(totals[name], _TWO),
            payments=payments[name],
            average=quantize_to(totals[name] / payments[name], _TWO) if payments[name] else ZERO,
            share=quantize_to(totals[name] / whole * 100, _TWO) if whole > 0 else ZERO,
            series=[quantize_to(v, _TWO) for v in series[name]],
        )
        for name in ranked[:limit]
    ]
    return MerchantSpendingResponse(
        currency=await get_base_currency(db, user_id),
        months=months,
        month_labels=labels,
        total=quantize_to(whole, _TWO),
        merchant_count=len(ranked),
        merchants=merchants,
    )
