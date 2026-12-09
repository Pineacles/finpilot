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
from app.services import paid_in
from app.services.portfolio.account_values import values_from_payload
from app.services.portfolio.valuation import build_holdings_payload
from app.services.user_time import user_today


async def build_overview(db: AsyncSession, user: User) -> OverviewResponse:
    # Portfolio: the shared valuation (live prices, each holding converted to the base currency, cash
    # of every broker account included), so net worth never adds up numbers in different currencies.
    positions = (
        (await db.execute(select(StockPosition).where(StockPosition.user_id == user.id))).scalars().all()
    )
    payload = await build_holdings_payload(db, user.id, positions)
    portfolio_value = payload["total_value"] + payload["cash_balance"]
    portfolio_pnl = payload["total_pnl"]
    portfolio_pnl_pct = quantize_to(payload["total_pnl_pct"], "0.01")

    # Accounts with computed balances
    raw_accounts = (await db.execute(select(Account).where(Account.user_id == user.id))).scalars().all()

    tracks = await paid_in.tracks(db, user.id)
    today = await user_today(db, user.id)
    broker_value = values_from_payload(payload, positions, [a.id for a in raw_accounts if a.kind == "broker"])
    accounts = []
    bank_balance = ZERO
    cc_balance = ZERO
    paid_in_total = ZERO
    for acct in raw_accounts:
        track = tracks.get(acct.id)
        balance = (
            track.value_on(today)
            if track is not None
            else broker_value[acct.id]
            if acct.kind == "broker"
            else await account_service.compute_account_balance(db, user.id, acct)
        )

        accounts.append(
            AccountBalance(
                id=acct.id,
                name=acct.name,
                type=account_service.api_account_type(acct.kind),
                currency=acct.currency,
                balance=balance,
                basis=track.basis(today) if track is not None else None,
            )
        )
        if track is not None and balance is not None:
            paid_in_total += balance

        if acct.kind == "bank" and balance is not None:
            bank_balance += balance
        elif acct.kind == "card" and balance is not None:
            cc_balance += balance  # Will be negative (debt)

    # Recent transactions
    recent_rows = await db.execute(
        select(Transaction, Category)
        .outerjoin(Category, Transaction.category_id == Category.id)
        .where(Transaction.user_id == user.id)
        .order_by(desc(Transaction.date), desc(Transaction.id))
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
        net_worth=portfolio_value + bank_balance + cc_balance + paid_in_total,
        portfolio_value=portfolio_value,
        portfolio_pnl=portfolio_pnl,
        portfolio_pnl_pct=portfolio_pnl_pct,
        accounts=accounts,
        recent_transactions=recent,
        budget_health=budget_health,
    )
