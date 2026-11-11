from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import get_current_user
from app.core.database import get_db
from app.core.money import ZERO, quantize_to
from app.models.account import Account
from app.models.categorization import Category
from app.models.ledger import Transaction
from app.models.planning import Budget
from app.models.portfolio import StockPosition
from app.models.user import User
from app.schemas.dashboard import (
    AccountBalance,
    AccountOut,
    CreditCardAccountResponse,
    OverviewResponse,
    RecentTransaction,
    SetBalanceRequest,
    SetBalanceResponse,
    SettlementPatternsRequest,
)
from app.services import accounts as account_service
from app.services.accounts import AccountNotFoundError
from app.services.market.quote_store import last_price_major, load_quotes

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


@router.get("/overview", response_model=OverviewResponse)
async def get_overview(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # Portfolio
    result = await db.execute(select(StockPosition).where(StockPosition.user_id == user.id))
    positions = result.scalars().all()
    stored = await load_quotes(db, {p.symbol for p in positions})
    portfolio_value = sum(
        ((last_price_major(stored.get(p.symbol)) or p.avg_cost_price) * p.quantity for p in positions),
        ZERO,
    )
    portfolio_cost = sum((p.avg_cost_price * p.quantity for p in positions), ZERO)
    portfolio_pnl = portfolio_value - portfolio_cost
    portfolio_pnl_pct = quantize_to(portfolio_pnl / portfolio_cost * 100, "0.01") if portfolio_cost else ZERO

    # Accounts with computed balances
    result = await db.execute(select(Account).where(Account.user_id == user.id))
    raw_accounts = result.scalars().all()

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
    result = await db.execute(
        select(Transaction, Category)
        .outerjoin(Category, Transaction.category_id == Category.id)
        .where(Transaction.user_id == user.id)
        .order_by(desc(Transaction.date))
        .limit(5)
    )
    recent = []
    for txn, cat in result.all():
        recent.append(
            RecentTransaction(
                id=txn.id,
                date=txn.date.isoformat(),
                merchant=txn.merchant,
                amount=txn.amount,
                currency=txn.currency,
                category_name=cat.name if cat else None,
            )
        )

    # Budget health (simple: how much spent vs budget for active budgets)
    result = await db.execute(select(Budget).where(Budget.user_id == user.id))
    budgets = result.scalars().all()
    budget_health = []
    for b in budgets:
        budget_health.append(
            {
                "id": b.id,
                "name": b.name,
                "amount": b.amount,
                "period": b.period,
                "spent": ZERO,  # Will be computed properly when transactions exist
            }
        )

    net_worth = portfolio_value + bank_balance + cc_balance

    return OverviewResponse(
        display_name=user.display_name,
        net_worth=net_worth,
        portfolio_value=portfolio_value,
        portfolio_pnl=portfolio_pnl,
        portfolio_pnl_pct=portfolio_pnl_pct,
        accounts=accounts,
        recent_transactions=recent,
        budget_health=budget_health,
    )


@router.get("/accounts", response_model=list[AccountOut])
async def list_accounts(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Every account (bank/credit_card/brokerage) with its computed
    (anchor-aware) balance."""
    return await account_service.list_accounts_with_balances(db, user.id)


@router.post("/accounts/{account_id}/set-balance", response_model=SetBalanceResponse)
async def set_account_balance(
    account_id: str,
    body: SetBalanceRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Set the actual balance for an account. Stores directly; no fake transactions."""
    try:
        previous, account = await account_service.set_account_balance(db, user.id, account_id, body.balance)
    except AccountNotFoundError:
        raise HTTPException(status_code=404, detail="Account not found")

    return {
        "status": "ok",
        "previous_balance": previous,
        "new_balance": body.balance,
        "balance_date": account.opening_balance_date.isoformat(),
    }


@router.get("/accounts/credit-cards", response_model=list[CreditCardAccountResponse])
async def list_credit_card_accounts(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Credit-card accounts with their configured settlement-match patterns
    (for the Settings > Accounts UI). Empty/None patterns means the account
    falls back to the card connector's default patterns (card settlement package)."""
    return await account_service.get_credit_card_accounts(db, user.id)


@router.patch("/accounts/{account_id}/settlement-patterns", response_model=CreditCardAccountResponse)
async def update_settlement_patterns(
    account_id: str,
    body: SettlementPatternsRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Configure the issuer-match keywords used to detect this credit card's
    settlement payment on bank import (card settlement package)."""
    try:
        return await account_service.update_settlement_patterns(db, user.id, account_id, body.patterns)
    except AccountNotFoundError:
        raise HTTPException(status_code=404, detail="Account not found")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
