from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import get_current_user
from app.core.database import get_db
from app.models.user import User
from app.schemas.dashboard import (
    AccountOut,
    CreditCardAccountResponse,
    OverviewResponse,
    SetBalanceRequest,
    SetBalanceResponse,
    SettlementPatternsRequest,
)
from app.schemas.month import MonthSummary
from app.services import accounts as account_service
from app.services import month_summary, overview
from app.services.accounts import AccountNotFoundError

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


@router.get("/overview", response_model=OverviewResponse)
async def get_overview(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await overview.build_overview(db, user)


@router.get("/month-summary", response_model=MonthSummary)
async def get_month_summary(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """The month tile: spent this month (booked and pending), what is owed per card, and the safe
    to spend until payday. Needs `payday` and `monthly_spending_plan` in the settings; unset ones
    come back as null and are listed in `needs_setup`."""
    return await month_summary.month_summary(db, user.id)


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

    anchor = account.opening_balance_date
    assert anchor is not None  # set_account_balance always sets the anchor date
    return {
        "status": "ok",
        "previous_balance": previous,
        "new_balance": body.balance,
        "balance_date": anchor.isoformat(),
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
