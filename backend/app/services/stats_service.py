"""Business logic for monthly/yearly statistics.

Shared between the JWT-authenticated dashboard router (stats.py) and the
API-key agent router (agent_finance_router.py).
"""

from datetime import date, timedelta
from decimal import Decimal

from dateutil.relativedelta import relativedelta
from sqlalchemy import and_, case, extract, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.money import ZERO, quantize_to, to_decimal
from app.models.account import Account
from app.models.categorization import Category
from app.models.ledger import Transaction
from app.models.planning import Budget, RecurringExpense
from app.models.portfolio import PortfolioSnapshot
from app.services.account_service import api_account_type
from app.services.user_time import user_today

# Category names that represent internal money movement (not real income/
# expense) and should be excluded from income/expense/category aggregates.
#
# NOTE: "Viseca Bill Payment" used to be listed here too, but it is only ever
# used as a *merchant* name (see services/csv_import.py), never a category
# name. Viseca settlement transactions are categorized "Transfer" (see
# services/seed_merchants.py). Category.name.in_(["Viseca Bill Payment"])
# never matched anything, so it was silently dead. Transactions carry no
# persisted payment_type/payment_method column (that's a transient import-time
# hint only), so category-name exclusion is the only signal available.
TRANSFER_CATEGORY_NAMES = ["Transfer"]


def exclude_transfer_category(transfer_cat_ids: set[str]):
    """WHERE condition that drops Transfer-categorized rows without also
    dropping *uncategorized* rows.

    SQL's `category_id NOT IN (...)` evaluates to NULL (excluded by WHERE)
    when category_id IS NULL, so a naive `.notin_(transfer_cat_ids)` used to
    silently exclude every uncategorized transaction from income/expense
    totals and the category breakdown once the user had any Transfer
    category at all. Explicitly allowing NULL through fixes that.

    Shared with agent_finance_router.financial_summary so the AI-agent
    summary and the dashboard stats never disagree on what counts as
    income/expense.
    """
    return or_(Transaction.category_id.is_(None), Transaction.category_id.notin_(transfer_cat_ids))


async def get_transfer_category_ids(db: AsyncSession, user_id: str) -> set[str]:
    transfer_cats = await db.execute(
        select(Category.id).where(
            and_(
                Category.user_id == user_id,
                Category.name.in_(TRANSFER_CATEGORY_NAMES),
            )
        )
    )
    return {r[0] for r in transfer_cats.all()}


def _pct(part: Decimal, whole: Decimal) -> Decimal:
    return quantize_to(part / whole * 100, "0.01") if whole else ZERO


def _avg(total: Decimal, count: Decimal | int) -> Decimal:
    return quantize_to(total / count, "0.01") if count else ZERO


async def monthly_stats(
    db: AsyncSession, user_id: str, year: int | None = None, month: int | None = None
) -> dict:
    today = await user_today(db, user_id)
    y = year or today.year
    m = month or today.month
    month_start = date(y, m, 1)
    month_end = (month_start + relativedelta(months=1)) - timedelta(days=1)
    prev_start = month_start - relativedelta(months=1)
    prev_end = month_start - timedelta(days=1)

    transfer_cat_ids = await get_transfer_category_ids(db, user_id)

    async def _period_totals(start: date, end: date):
        # Exclude transfers from income/expense totals
        conditions = [
            Transaction.user_id == user_id,
            Transaction.date >= start,
            Transaction.date <= end,
        ]
        if transfer_cat_ids:
            conditions.append(exclude_transfer_category(transfer_cat_ids))

        result = await db.execute(
            select(
                func.coalesce(func.sum(case((Transaction.amount > 0, Transaction.amount), else_=0)), 0).label(
                    "income"
                ),
                func.coalesce(
                    func.sum(case((Transaction.amount < 0, func.abs(Transaction.amount)), else_=0)), 0
                ).label("expenses"),
                func.count(Transaction.id).label("txn_count"),
            ).where(and_(*conditions))
        )
        row = result.one()
        return {
            "income": to_decimal(row.income),
            "expenses": to_decimal(row.expenses),
            "txn_count": int(row.txn_count),
        }

    current = await _period_totals(month_start, month_end)
    previous = await _period_totals(prev_start, prev_end)

    current["net"] = current["income"] - current["expenses"]
    current["savings_rate"] = _pct(current["net"], current["income"])
    days_elapsed = min((today - month_start).days + 1, (month_end - month_start).days + 1)
    current["avg_daily_spend"] = _avg(current["expenses"], days_elapsed)

    # Month-over-month change
    mom = {}
    for key in ["income", "expenses", "net"]:
        prev_val = previous.get(key, previous["income"] - previous["expenses"] if key == "net" else ZERO)
        if key == "net":
            prev_val = previous["income"] - previous["expenses"]
        curr_val = current[key]
        mom[key] = {
            "current": curr_val,
            "previous": prev_val,
            "change": curr_val - prev_val,
            "change_pct": _pct(curr_val - prev_val, prev_val),
        }

    # Spending by category
    cat_result = await db.execute(
        select(
            Category.id,
            Category.name,
            Category.color,
            func.coalesce(func.sum(func.abs(Transaction.amount)), 0).label("total"),
            func.count(Transaction.id).label("count"),
        )
        .outerjoin(Category, Transaction.category_id == Category.id)
        .where(
            and_(
                Transaction.user_id == user_id,
                Transaction.date >= month_start,
                Transaction.date <= month_end,
                Transaction.amount < 0,
                exclude_transfer_category(transfer_cat_ids) if transfer_cat_ids else True,
            )
        )
        .group_by(Category.id, Category.name, Category.color)
        .order_by(func.sum(func.abs(Transaction.amount)).desc())
    )
    categories = [
        {
            "id": r.id,
            "name": r.name or "Uncategorized",
            "color": r.color,
            "total": to_decimal(r.total),
            "count": int(r.count),
        }
        for r in cat_result.all()
    ]

    # Top merchants
    merchant_result = await db.execute(
        select(
            Transaction.merchant,
            func.coalesce(func.sum(func.abs(Transaction.amount)), 0).label("total"),
            func.count(Transaction.id).label("count"),
        )
        .where(
            and_(
                Transaction.user_id == user_id,
                Transaction.date >= month_start,
                Transaction.date <= month_end,
                Transaction.amount < 0,
            )
        )
        .group_by(Transaction.merchant)
        .order_by(func.sum(func.abs(Transaction.amount)).desc())
        .limit(10)
    )
    top_merchants = [
        {"merchant": r.merchant, "total": to_decimal(r.total), "count": int(r.count)}
        for r in merchant_result.all()
    ]

    # Daily spending for velocity chart
    daily_result = await db.execute(
        select(
            Transaction.date,
            func.coalesce(func.sum(func.abs(Transaction.amount)), 0).label("total"),
        )
        .where(
            and_(
                Transaction.user_id == user_id,
                Transaction.date >= month_start,
                Transaction.date <= month_end,
                Transaction.amount < 0,
            )
        )
        .group_by(Transaction.date)
        .order_by(Transaction.date)
    )
    daily_spend = [{"date": r.date.isoformat(), "amount": to_decimal(r.total)} for r in daily_result.all()]

    # Cumulative spending (for velocity curve)
    cumulative = []
    running = ZERO
    for d in daily_spend:
        running += d["amount"]
        cumulative.append({"date": d["date"], "cumulative": running})

    # Budget vs actual
    budget_result = await db.execute(
        select(Budget, Category)
        .outerjoin(Category, Budget.category_id == Category.id)
        .where(Budget.user_id == user_id)
    )
    budget_vs_actual = []
    for budget, cat in budget_result.all():
        spent_q = select(func.coalesce(func.sum(func.abs(Transaction.amount)), 0)).where(
            and_(
                Transaction.user_id == user_id,
                Transaction.date >= month_start,
                Transaction.date <= month_end,
                Transaction.amount < 0,
            )
        )
        if budget.category_id:
            spent_q = spent_q.where(Transaction.category_id == budget.category_id)
        spent = to_decimal((await db.execute(spent_q)).scalar())
        budget_vs_actual.append(
            {
                "name": budget.name,
                "category": cat.name if cat else "All",
                "budget": budget.amount,
                "spent": spent,
                "remaining": max(budget.amount - spent, ZERO),
                "pct": _pct(spent, budget.amount),
            }
        )

    # Recurring vs discretionary
    rec_result = await db.execute(
        select(func.coalesce(func.sum(RecurringExpense.amount), 0)).where(
            and_(RecurringExpense.user_id == user_id, RecurringExpense.active == True)
        )
    )
    recurring_total = to_decimal(rec_result.scalar())

    # Spending by account (bank vs credit card)
    acct_result = await db.execute(
        select(
            Account.name,
            Account.kind,
            func.coalesce(func.sum(func.abs(Transaction.amount)), 0).label("total"),
            func.count(Transaction.id).label("count"),
        )
        .join(Account, Transaction.account_id == Account.id)
        .where(
            and_(
                Transaction.user_id == user_id,
                Transaction.date >= month_start,
                Transaction.date <= month_end,
                Transaction.amount < 0,
                exclude_transfer_category(transfer_cat_ids) if transfer_cat_ids else True,
            )
        )
        .group_by(Account.name, Account.kind)
    )
    account_breakdown = [
        {
            "name": r.name,
            "type": api_account_type(r.kind),
            "total": to_decimal(r.total),
            "count": int(r.count),
        }
        for r in acct_result.all()
    ]

    return {
        "period": {"year": y, "month": m, "start": month_start.isoformat(), "end": month_end.isoformat()},
        "summary": current,
        "comparison": mom,
        "categories": categories,
        "top_merchants": top_merchants,
        "daily_spend": daily_spend,
        "spending_velocity": cumulative,
        "budget_vs_actual": budget_vs_actual,
        "recurring_vs_discretionary": {
            "recurring": recurring_total,
            "discretionary": max(current["expenses"] - recurring_total, ZERO),
        },
        "account_breakdown": account_breakdown,
    }


async def yearly_stats(db: AsyncSession, user_id: str, year: int | None = None) -> dict:
    today = await user_today(db, user_id)
    y = year or today.year
    year_start = date(y, 1, 1)
    year_end = date(y, 12, 31)
    prev_year_start = date(y - 1, 1, 1)
    prev_year_end = date(y - 1, 12, 31)

    transfer_cat_ids = await get_transfer_category_ids(db, user_id)

    async def _year_totals(start: date, end: date):
        conditions = [
            Transaction.user_id == user_id,
            Transaction.date >= start,
            Transaction.date <= end,
        ]
        if transfer_cat_ids:
            conditions.append(exclude_transfer_category(transfer_cat_ids))

        result = await db.execute(
            select(
                func.coalesce(func.sum(case((Transaction.amount > 0, Transaction.amount), else_=0)), 0).label(
                    "income"
                ),
                func.coalesce(
                    func.sum(case((Transaction.amount < 0, func.abs(Transaction.amount)), else_=0)), 0
                ).label("expenses"),
                func.count(Transaction.id).label("txn_count"),
            ).where(and_(*conditions))
        )
        row = result.one()
        return {
            "income": to_decimal(row.income),
            "expenses": to_decimal(row.expenses),
            "txn_count": int(row.txn_count),
        }

    current = await _year_totals(year_start, year_end)
    previous = await _year_totals(prev_year_start, prev_year_end)

    current["net"] = current["income"] - current["expenses"]
    current["savings_rate"] = _pct(current["net"], current["income"])
    months_elapsed = min(Decimal((today - year_start).days) / Decimal("30.44"), Decimal(12))
    current["avg_monthly_spend"] = _avg(current["expenses"], months_elapsed)
    current["avg_monthly_income"] = _avg(current["income"], months_elapsed)

    # YoY change
    yoy = {}
    for key in ["income", "expenses"]:
        prev_val = previous[key]
        curr_val = current[key]
        yoy[key] = {
            "current": curr_val,
            "previous": prev_val,
            "change": curr_val - prev_val,
            "change_pct": _pct(curr_val - prev_val, prev_val),
        }
    prev_net = previous["income"] - previous["expenses"]
    yoy["net"] = {
        "current": current["net"],
        "previous": prev_net,
        "change": current["net"] - prev_net,
        "change_pct": _pct(current["net"] - prev_net, abs(prev_net)),
    }

    # Monthly breakdown for the year
    monthly_result = await db.execute(
        select(
            extract("month", Transaction.date).label("month"),
            func.coalesce(func.sum(case((Transaction.amount > 0, Transaction.amount), else_=0)), 0).label(
                "income"
            ),
            func.coalesce(
                func.sum(case((Transaction.amount < 0, func.abs(Transaction.amount)), else_=0)), 0
            ).label("expenses"),
        )
        .where(
            and_(Transaction.user_id == user_id, Transaction.date >= year_start, Transaction.date <= year_end)
        )
        .group_by("month")
        .order_by("month")
    )
    monthly = [
        {
            "month": int(r.month),
            "income": to_decimal(r.income),
            "expenses": to_decimal(r.expenses),
            "net": to_decimal(r.income) - to_decimal(r.expenses),
        }
        for r in monthly_result.all()
    ]

    # Annual category breakdown
    cat_result = await db.execute(
        select(
            Category.id,
            Category.name,
            Category.color,
            func.coalesce(func.sum(func.abs(Transaction.amount)), 0).label("total"),
            func.count(Transaction.id).label("count"),
        )
        .outerjoin(Category, Transaction.category_id == Category.id)
        .where(
            and_(
                Transaction.user_id == user_id,
                Transaction.date >= year_start,
                Transaction.date <= year_end,
                Transaction.amount < 0,
            )
        )
        .group_by(Category.id, Category.name, Category.color)
        .order_by(func.sum(func.abs(Transaction.amount)).desc())
    )
    categories = [
        {
            "id": r.id,
            "name": r.name or "Uncategorized",
            "color": r.color,
            "total": to_decimal(r.total),
            "count": int(r.count),
        }
        for r in cat_result.all()
    ]

    # Category trends (per month per category, top 5)
    top_cat_names = [c["name"] for c in categories[:5]]
    category_trends = []
    if top_cat_names:
        trend_result = await db.execute(
            select(
                extract("month", Transaction.date).label("month"),
                Category.name,
                func.coalesce(func.sum(func.abs(Transaction.amount)), 0).label("total"),
            )
            .outerjoin(Category, Transaction.category_id == Category.id)
            .where(
                and_(
                    Transaction.user_id == user_id,
                    Transaction.date >= year_start,
                    Transaction.date <= year_end,
                    Transaction.amount < 0,
                    Category.name.in_(top_cat_names),
                )
            )
            .group_by("month", Category.name)
            .order_by("month")
        )
        for r in trend_result.all():
            category_trends.append({"month": int(r.month), "category": r.name, "total": to_decimal(r.total)})

    # Net worth change (portfolio snapshots)
    snapshots_result = await db.execute(
        select(PortfolioSnapshot)
        .where(and_(PortfolioSnapshot.user_id == user_id, PortfolioSnapshot.snapshot_date >= year_start))
        .order_by(PortfolioSnapshot.snapshot_date)
    )
    snapshots = [
        {"date": s.snapshot_date.isoformat(), "value": s.total_value, "pnl": s.total_pnl}
        for s in snapshots_result.scalars().all()
    ]

    # Top merchants for the year
    merchant_result = await db.execute(
        select(
            Transaction.merchant,
            func.coalesce(func.sum(func.abs(Transaction.amount)), 0).label("total"),
            func.count(Transaction.id).label("count"),
        )
        .where(
            and_(
                Transaction.user_id == user_id,
                Transaction.date >= year_start,
                Transaction.date <= year_end,
                Transaction.amount < 0,
            )
        )
        .group_by(Transaction.merchant)
        .order_by(func.sum(func.abs(Transaction.amount)).desc())
        .limit(10)
    )
    top_merchants = [
        {"merchant": r.merchant, "total": to_decimal(r.total), "count": int(r.count)}
        for r in merchant_result.all()
    ]

    return {
        "period": {"year": y},
        "summary": current,
        "comparison": yoy,
        "monthly": monthly,
        "categories": categories,
        "category_trends": category_trends,
        "top_merchants": top_merchants,
        "net_worth_history": snapshots,
    }
