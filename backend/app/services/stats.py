"""Business logic for monthly/yearly statistics, shared by the dashboard routers and the agent API."""

from datetime import date, timedelta
from decimal import Decimal

from dateutil.relativedelta import relativedelta
from sqlalchemy import ColumnElement, and_, case, extract, func, not_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.money import ZERO, quantize_to, to_decimal
from app.models.account import Account
from app.models.categorization import Category
from app.models.enums import CategoryType, TransactionKind, TransactionStatus
from app.models.ledger import Transaction, TransactionSplit
from app.models.planning import Budget, RecurringExpense
from app.models.portfolio import PortfolioSnapshot
from app.models.trips import Trip
from app.schemas.finance import CashFlowMonth
from app.services.accounts import api_account_type
from app.services.user_time import user_today


def counts_in_flow(*, lines: bool = False) -> ColumnElement[bool]:
    """WHERE condition for rows that are income or spending.

    Only `regular` rows count: transfers between own accounts, card bill settlements and
    adjustments move money without earning or spending it. `void` rows (expired or contradicted
    pending rows) never count. `pending` rows DO count, on their event `date`: a card purchase is
    spending the day it was made, not the day the bill is paid. A row in a category of type
    `transfer` (a payment to a friend, for example) is excluded as before; rows without a category
    are included.

    `lines=True` applies the transfer-category rule to the line category (a split part, or the parent
    when it is not split) and needs the outer join on `TransactionSplit` (`SPLIT_JOIN`); every total
    that sums `line_*` amounts uses it so totals and the category view agree. Without it the rule
    looks at the parent's category only.

    Rows of a confirmed trip are left out (unless that trip counts), so budgets, usual-month figures and
    category trends describe everyday life; the trip page shows the trip's own totals.

    Shared with the agent summary so both surfaces agree on what counts.
    """
    transfer_categories = select(Category.id).where(Category.type == CategoryType.TRANSFER.value)
    category = line_category_id() if lines else Transaction.category_id
    # A confirmed trip stays out of the everyday figures unless the owner set it to count.
    counted_trips = select(Trip.id).where(Trip.count_in_averages.is_(True))
    return and_(
        Transaction.kind == TransactionKind.REGULAR.value,
        Transaction.status != TransactionStatus.VOID.value,
        or_(category.is_(None), category.not_in(transfer_categories)),
        or_(Transaction.trip_id.is_(None), Transaction.trip_id.in_(counted_trips)),
    )


def is_refund() -> ColumnElement[bool]:
    """Money coming back to a card account (a refund or credit note). It reduces spending (in its
    category, in budgets and in the month's expenses) instead of counting as income: a card holds no
    income. The card bill payment is a settlement row and never reaches this condition. Credits on
    bank accounts keep counting as income, as before."""
    card_accounts = select(Account.id).where(Account.kind == "card").correlate(None)
    return and_(Transaction.amount > 0, Transaction.account_id.in_(card_accounts))


def is_spending_row() -> ColumnElement[bool]:
    """Rows that belong to spending: money out, or a refund (which counts negatively)."""
    return or_(Transaction.amount < 0, is_refund())


def is_spending_line() -> ColumnElement[bool]:
    """`is_spending_row` for one line, minus lines filed under a category of type `income`.

    Money out under an income category (a repayment booked against "Salary", say) is neither
    spending nor income, so the spending breakdowns (averages, statistics page) leave it out and
    their totals and category lists agree. Needs `SPLIT_JOIN`, like every `line_*` column."""
    income_categories = select(Category.id).where(Category.type == CategoryType.INCOME.value)
    category = line_category_id()
    return and_(is_spending_row(), or_(category.is_(None), category.not_in(income_categories)))


def spend_amount() -> ColumnElement[Decimal]:
    """The row's contribution to spending: the amount spent, or minus the amount refunded."""
    return case((is_spending_row(), -Transaction.amount), else_=0)


def income_amount() -> ColumnElement[Decimal]:
    """The row's contribution to income: money in that is not a refund."""
    return case((and_(Transaction.amount > 0, not_(is_refund())), Transaction.amount), else_=0)


# A split transaction counts through its allocations: one line per allocation, each with its own
# category and part of the amount (same sign as the transaction), instead of the transaction's own
# category. Queries that group or filter by category join `TransactionSplit` on the transaction
# (`SPLIT_JOIN`, an outer join: an unsplit transaction is one line) and use the `line_*` columns.
SPLIT_JOIN = TransactionSplit.transaction_id == Transaction.id


def line_category_id() -> ColumnElement[str]:
    return func.coalesce(TransactionSplit.category_id, Transaction.category_id)


def line_amount() -> ColumnElement[Decimal]:
    return func.coalesce(TransactionSplit.amount, Transaction.amount)


def line_income() -> ColumnElement[Decimal]:
    """`income_amount` of one line (an allocation, or the whole transaction when it is not split)."""
    return case((and_(line_amount() > 0, not_(is_refund())), line_amount()), else_=0)


def line_spend() -> ColumnElement[Decimal]:
    """`spend_amount` of one line (an allocation, or the whole transaction when it is not split)."""
    return case((is_spending_row(), -line_amount()), else_=0)


async def spent_between(
    db: AsyncSession, user_id: str, start: date, end: date, *, pending_only: bool = False
) -> Decimal:
    """Spending from `start` to `end` (inclusive, event dates): booked and pending purchases, refunds
    counted negatively, card purchases on the day they were made, transfers and bill settlements
    and lines under an income category left out (the same rule as the statistics page). `pending_only` returns just the part that is still pending."""
    conditions = [
        Transaction.user_id == user_id,
        counts_in_flow(lines=True),
        is_spending_line(),
        Transaction.date >= start,
        Transaction.date <= end,
    ]
    if pending_only:
        conditions.append(Transaction.status == TransactionStatus.PENDING.value)
    total = (
        await db.execute(
            select(func.coalesce(func.sum(line_spend()), 0))
            .select_from(Transaction)
            .outerjoin(TransactionSplit, SPLIT_JOIN)
            .where(and_(*conditions))
        )
    ).scalar()
    return to_decimal(total)


async def daily_spend(db: AsyncSession, user_id: str, start: date, end: date) -> dict[date, Decimal]:
    """Spending per day from `start` to `end` (inclusive), by the same rule as `spent_between`. Days
    without spending are absent."""
    rows = (
        await db.execute(
            select(Transaction.date, func.coalesce(func.sum(line_spend()), 0))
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
            .group_by(Transaction.date)
        )
    ).all()
    return {day: to_decimal(total) for day, total in rows}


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

    async def _period_totals(start: date, end: date):
        # Exclude transfers from income/expense totals
        conditions = [
            Transaction.user_id == user_id,
            counts_in_flow(lines=True),
            Transaction.date >= start,
            Transaction.date <= end,
        ]

        result = await db.execute(
            select(
                func.coalesce(func.sum(line_income()), 0).label("income"),
                func.coalesce(func.sum(line_spend()), 0).label("expenses"),
                func.count(func.distinct(Transaction.id)).label("txn_count"),
            )
            .select_from(Transaction)
            .outerjoin(TransactionSplit, SPLIT_JOIN)
            .where(and_(*conditions))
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
            func.coalesce(func.sum(line_spend()), 0).label("total"),
            func.count().label("count"),
        )
        .select_from(Transaction)
        .outerjoin(TransactionSplit, SPLIT_JOIN)
        .outerjoin(Category, line_category_id() == Category.id)
        .where(
            and_(
                Transaction.user_id == user_id,
                counts_in_flow(lines=True),
                Transaction.date >= month_start,
                Transaction.date <= month_end,
                is_spending_row(),
            )
        )
        .group_by(Category.id, Category.name, Category.color)
        .order_by(func.sum(line_spend()).desc())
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
            func.coalesce(func.sum(line_spend()), 0).label("total"),
            func.count(func.distinct(Transaction.id)).label("count"),
        )
        .select_from(Transaction)
        .outerjoin(TransactionSplit, SPLIT_JOIN)
        .where(
            and_(
                Transaction.user_id == user_id,
                counts_in_flow(lines=True),
                Transaction.date >= month_start,
                Transaction.date <= month_end,
                is_spending_row(),
            )
        )
        .group_by(Transaction.merchant)
        .order_by(func.sum(line_spend()).desc())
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
            func.coalesce(func.sum(line_spend()), 0).label("total"),
        )
        .select_from(Transaction)
        .outerjoin(TransactionSplit, SPLIT_JOIN)
        .where(
            and_(
                Transaction.user_id == user_id,
                counts_in_flow(lines=True),
                Transaction.date >= month_start,
                Transaction.date <= month_end,
                is_spending_row(),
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
        spent_q = (
            select(func.coalesce(func.sum(line_spend()), 0))
            .select_from(Transaction)
            .outerjoin(TransactionSplit, SPLIT_JOIN)
            .where(
                and_(
                    Transaction.user_id == user_id,
                    counts_in_flow(lines=True),
                    Transaction.date >= month_start,
                    Transaction.date <= month_end,
                    is_spending_row(),
                )
            )
        )
        if budget.category_id:
            spent_q = spent_q.where(line_category_id() == budget.category_id)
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
            func.coalesce(func.sum(line_spend()), 0).label("total"),
            func.count(func.distinct(Transaction.id)).label("count"),
        )
        .select_from(Transaction)
        .outerjoin(TransactionSplit, SPLIT_JOIN)
        .join(Account, Transaction.account_id == Account.id)
        .where(
            and_(
                Transaction.user_id == user_id,
                counts_in_flow(lines=True),
                Transaction.date >= month_start,
                Transaction.date <= month_end,
                is_spending_row(),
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

    async def _year_totals(start: date, end: date):
        conditions = [
            Transaction.user_id == user_id,
            counts_in_flow(lines=True),
            Transaction.date >= start,
            Transaction.date <= end,
        ]

        result = await db.execute(
            select(
                func.coalesce(func.sum(line_income()), 0).label("income"),
                func.coalesce(func.sum(line_spend()), 0).label("expenses"),
                func.count(func.distinct(Transaction.id)).label("txn_count"),
            )
            .select_from(Transaction)
            .outerjoin(TransactionSplit, SPLIT_JOIN)
            .where(and_(*conditions))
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
            func.coalesce(func.sum(line_income()), 0).label("income"),
            func.coalesce(func.sum(line_spend()), 0).label("expenses"),
        )
        .select_from(Transaction)
        .outerjoin(TransactionSplit, SPLIT_JOIN)
        .where(
            and_(
                Transaction.user_id == user_id,
                counts_in_flow(lines=True),
                Transaction.date >= year_start,
                Transaction.date <= year_end,
            )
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
            func.coalesce(func.sum(line_spend()), 0).label("total"),
            func.count().label("count"),
        )
        .select_from(Transaction)
        .outerjoin(TransactionSplit, SPLIT_JOIN)
        .outerjoin(Category, line_category_id() == Category.id)
        .where(
            and_(
                Transaction.user_id == user_id,
                counts_in_flow(lines=True),
                Transaction.date >= year_start,
                Transaction.date <= year_end,
                is_spending_row(),
            )
        )
        .group_by(Category.id, Category.name, Category.color)
        .order_by(func.sum(line_spend()).desc())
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
                func.coalesce(func.sum(line_spend()), 0).label("total"),
            )
            .select_from(Transaction)
            .outerjoin(TransactionSplit, SPLIT_JOIN)
            .outerjoin(Category, line_category_id() == Category.id)
            .where(
                and_(
                    Transaction.user_id == user_id,
                    counts_in_flow(lines=True),
                    Transaction.date >= year_start,
                    Transaction.date <= year_end,
                    is_spending_row(),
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
            func.coalesce(func.sum(line_spend()), 0).label("total"),
            func.count(func.distinct(Transaction.id)).label("count"),
        )
        .select_from(Transaction)
        .outerjoin(TransactionSplit, SPLIT_JOIN)
        .where(
            and_(
                Transaction.user_id == user_id,
                counts_in_flow(lines=True),
                Transaction.date >= year_start,
                Transaction.date <= year_end,
                is_spending_row(),
            )
        )
        .group_by(Transaction.merchant)
        .order_by(func.sum(line_spend()).desc())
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


async def cashflow(db: AsyncSession, user_id: str, months: int) -> list[CashFlowMonth]:
    """Income and expenses per month for the last `months` months (the current one included)."""
    today = await user_today(db, user_id)
    start = (today - relativedelta(months=months - 1)).replace(day=1)

    result = await db.execute(
        select(
            extract("year", Transaction.date).label("year"),
            extract("month", Transaction.date).label("month"),
            func.sum(line_income()).label("income"),
            func.sum(line_spend()).label("expenses"),
        )
        .select_from(Transaction)
        .outerjoin(TransactionSplit, SPLIT_JOIN)
        .where(and_(Transaction.user_id == user_id, counts_in_flow(lines=True), Transaction.date >= start))
        .group_by("year", "month")
        .order_by("year", "month")
    )
    return [
        CashFlowMonth(
            month=f"{int(r.year)}-{int(r.month):02d}",
            income=to_decimal(r.income),
            expenses=to_decimal(r.expenses),
            net=to_decimal(r.income) - to_decimal(r.expenses),
        )
        for r in result.all()
    ]
