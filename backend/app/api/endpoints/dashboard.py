from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import get_current_user
from app.core.database import get_db
from app.core.ratelimit import ACCOUNT_CREATE_LIMIT, limiter
from app.models.enums import ActorKind
from app.models.user import User
from app.schemas.dashboard import (
    AccountCreate,
    AccountOut,
    AccountValueRequest,
    CardGapMonth,
    CreditCardAccountResponse,
    OverviewResponse,
    ReserveOut,
    ReserveTarget,
    SetBalanceRequest,
    SetBalanceResponse,
    SettlementPatternsRequest,
)
from app.schemas.month import MonthSummary
from app.schemas.reconcile_status import AccountReconcile
from app.services import accounts as account_service
from app.services import audit, card_gap_summary, month_summary, overview, paid_in, reconcile_status, reserve
from app.services.accounts import AccountNotFoundError
from app.services.user_time import user_today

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


@router.post("/accounts", response_model=AccountOut, status_code=201)
@limiter.limit(ACCOUNT_CREATE_LIMIT)
async def create_account(
    request: Request,
    body: AccountCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Add a bank or cash account by hand, optionally with its IBAN (so a statement import finds it) and
    today's balance. Cards, brokers and pension accounts come from their own screens."""
    try:
        account = await account_service.create_account(
            db,
            user.id,
            name=body.name,
            kind=body.kind,
            currency=body.currency or user.base_currency,
            iban=body.iban,
            opening_balance=body.opening_balance,
        )
    except account_service.AccountInvalidError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    except account_service.AccountExistsError:
        raise HTTPException(
            status_code=409, detail="An account with this name or IBAN exists already."
        ) from None
    await audit.record(
        db,
        action="account.created",
        actor_kind=ActorKind.USER,
        user_id=user.id,
        actor_email=user.email,
        entity_type="account",
        entity_id=account.id,
        after={"kind": account.kind, "currency": account.currency, "has_iban": account.iban is not None},
    )
    await db.commit()
    rows = await account_service.list_accounts_with_balances(db, user.id)
    return next(r for r in rows if r["id"] == account.id)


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


@router.post("/accounts/{account_id}/value", response_model=AccountOut)
async def set_account_value(
    account_id: str,
    body: AccountValueRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """The owner states what a pension-like account is worth today (or on `date`)."""
    today = await user_today(db, user.id)
    on = body.date or today
    if on > today:
        raise HTTPException(status_code=422, detail="The date cannot be in the future")
    await paid_in.record_value(db, user.id, account_id, body.value, on)
    await db.commit()
    rows = await account_service.list_accounts_with_balances(db, user.id)
    return next(r for r in rows if r["id"] == account_id)


@router.get("/card-gaps", response_model=list[CardGapMonth])
async def get_card_gaps(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Months with card spending that no imported bill itemises yet."""
    rows = await card_gap_summary.not_itemised_by_month(db, user.id)
    return [CardGapMonth(month=m, amount=a) for m, a in rows]


@router.get("/reserve", response_model=ReserveOut)
async def get_reserve(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Months of reserve: cash on bank accounts divided by usual monthly spending."""
    return await reserve.overview(db, user.id)


@router.put("/reserve", response_model=ReserveOut)
async def set_reserve_target(
    body: ReserveTarget, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    await reserve.set_target(db, user.id, body.target_months)
    return await reserve.overview(db, user.id)


@router.get("/accounts/reconcile-status", response_model=list[AccountReconcile])
async def get_reconcile_status(
    limit: int = Query(default=6, ge=1, le=50, description="statements listed per account"),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Per bank and card account: balanced, unverified, gap or mismatch, with the statements behind
    it. Read from what the import already stored (balances, bill totals); nothing is recomputed."""
    return await reconcile_status.reconcile_status(db, user.id, limit=limit)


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
