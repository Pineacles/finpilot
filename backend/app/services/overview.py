"""The dashboard overview: net worth, portfolio value, accounts, recent transactions, budgets."""

from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.money import ZERO, quantize_to
from app.models.account import Account
from app.models.categorization import Category
from app.models.ledger import Transaction
from app.models.planning import Budget
from app.models.portfolio import StockPosition
from app.models.user import User
from app.schemas.dashboard import AccountBalance, OverviewResponse, RecentTransaction
from app.services import accounts as account_service
from app.services.market.quote_store import last_price_major, load_quotes


async def build_overview(db: AsyncSession, user: User) -> OverviewResponse:
    # Portfolio
    positions = (
        (await db.execute(select(StockPosition).where(StockPosition.user_id == user.id))).scalars().all()
    )
    stored = await load_quotes(db, {p.symbol for p in positions})
    portfolio_value = sum(
        ((last_price_major(stored.get(p.symbol)) or p.avg_cost_price) * p.quantity for p in positions),
        ZERO,
    )
    portfolio_cost = sum((p.avg_cost_price * p.quantity for p in positions), ZERO)
    portfolio_pnl = portfolio_value - portfolio_cost
    portfolio_pnl_pct = quantize_to(portfolio_pnl / portfolio_cost * 100, "0.01") if portfolio_cost else ZERO

    # Accounts with computed balances
    raw_accounts = (await db.execute(select(Account).where(Account.user_id == user.id))).scalars().all()

    accounts = []
    bank_balance = ZERO
    cc_balance = ZERO
    for acct in raw_accounts:
        balance = await account_service.compute_account_balance(db, user.id, acct)

        accounts.append(
            AccountBalance(
                id=acct.id,
                name=acct.name,
                type=account_service.api_account_type(acct.kind),
                currency=acct.currency,
                balance=balance,
            )
        )

        if acct.kind == "bank":
            bank_balance += balance
        elif acct.kind == "card":
            cc_balance += balance  # Will be negative (debt)

    # Recent transactions
    recent_rows = await db.execute(
        select(Transaction, Category)
        .outerjoin(Category, Transaction.category_id == Category.id)
        .where(Transaction.user_id == user.id)
        .order_by(desc(Transaction.date))
        .limit(5)
    )
    recent = [
        RecentTransaction(
            id=txn.id,
            date=txn.date.isoformat(),
            merchant=txn.merchant,
            amount=txn.amount,
            currency=txn.currency,
            category_name=cat.name if cat else None,
        )
        for txn, cat in recent_rows.all()
    ]

    # Budget health (simple: how much spent vs budget for active budgets)
    budgets = (await db.execute(select(Budget).where(Budget.user_id == user.id))).scalars().all()
    budget_health = [
        {
            "id": b.id,
            "name": b.name,
            "amount": b.amount,
            "period": b.period,
            "spent": ZERO,  # Will be computed properly when transactions exist
        }
        for b in budgets
    ]

    return OverviewResponse(
        display_name=user.display_name,
        net_worth=portfolio_value + bank_balance + cc_balance,
        portfolio_value=portfolio_value,
        portfolio_pnl=portfolio_pnl,
        portfolio_pnl_pct=portfolio_pnl_pct,
        accounts=accounts,
        recent_transactions=recent,
        budget_health=budget_health,
    )
