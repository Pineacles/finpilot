from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import get_current_user
from app.core.clock import today, user_tz
from app.core.database import get_db
from app.models.user import User
from app.schemas.agent import DashboardTransactionDetail
from app.schemas.finance import (
    ActivityTransactionResponse,
    CategoryCreate,
    CategoryResponse,
    CategoryUpdate,
    SplitOut,
    SplitsIn,
    TransactionCreate,
    TransactionResponse,
    TransactionUpdate,
)
from app.services import transaction_service, transaction_splits
from app.services.agent import provenance
from app.services.transaction_service import TransactionFilter, TransactionNotFoundError

router = APIRouter(prefix="/api/dashboard", tags=["transactions"])


@router.get("/transactions", response_model=list[ActivityTransactionResponse])
async def list_transactions(
    category_id: str | None = None,
    include_children: bool = False,
    merchant: str | None = None,
    spending_only: bool = False,
    account_id: str | None = None,
    uncategorized: bool = False,
    transfers: bool | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    search: str | None = None,
    status: Literal["pending", "booked", "void"] | None = None,
    kind: Literal["regular", "transfer", "settlement", "adjustment"] | None = None,
    category_source: Literal[
        "rule", "merchant", "history", "classifier", "ai", "agent", "user", "trip", "card"
    ]
    | None = None,
    needs_review: bool | None = None,
    estimated: bool | None = None,
    limit: int = Query(default=50, ge=1, le=5000),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    flt = TransactionFilter(
        category_id=category_id,
        include_children=include_children,
        merchant=merchant,
        spending_only=spending_only,
        account_id=account_id,
        uncategorized=uncategorized,
        transfers=transfers,
        from_date=from_date,
        to_date=to_date,
        search=search,
        status=status,
        kind=kind,
        category_source=category_source,
        needs_review=needs_review,
        estimated=estimated,
    )
    return await transaction_service.list_transactions(
        db, user.id, flt=flt, limit=limit, offset=offset, with_bank_text=True
    )


class ListFacetsOut(BaseModel):
    pending: int
    review: int
    transfers: int
    uncategorized: int
    months: list[str]
    month: str | None
    spent: float
    pending_spent: float
    income: float
    transfers_volume: float


@router.get("/transactions/facets", response_model=ListFacetsOut)
async def list_facets(
    month: Annotated[str | None, Query(pattern=r"^\d{4}-\d{2}$")] = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Chip counts, months with rows and one month's card figures, over every transaction."""
    f = await transaction_service.list_facets(db, user.id, month=month, today=today(user_tz(user)))
    return ListFacetsOut(
        pending=f.pending,
        review=f.review,
        transfers=f.transfers,
        uncategorized=f.uncategorized,
        months=f.months,
        month=f.month,
        spent=float(f.spent),
        pending_spent=float(f.pending_spent),
        income=float(f.income),
        transfers_volume=float(f.transfer_volume),
    )


@router.get("/transactions/{transaction_id}", response_model=DashboardTransactionDetail)
async def get_transaction(
    transaction_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """One transaction with its provenance (where it came from), for the detail sheet and the review
    queue. Includes deleted ones; 404 for an unknown id or another user's."""
    return await provenance.get_dashboard_detail(db, user.id, transaction_id)


class SimilarCount(BaseModel):
    count: int


@router.get("/transactions/{transaction_id}/similar-count", response_model=SimilarCount)
async def similar_count(
    transaction_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """How many other payments carry the same merchant name (what "use this category for my other
    payments" would change). 404 for an unknown id or another user's."""
    return SimilarCount(count=await transaction_service.count_same_merchant(db, user.id, transaction_id))


@router.post("/transactions", response_model=TransactionResponse)
async def create_transaction(
    body: TransactionCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await transaction_service.create_transaction(db, user.id, body)


@router.patch("/transactions/{transaction_id}", response_model=TransactionResponse)
async def update_transaction(
    transaction_id: str,
    body: TransactionUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        return await transaction_service.update_transaction(db, user.id, transaction_id, body)
    except TransactionNotFoundError:
        raise HTTPException(status_code=404, detail="Transaction not found")


@router.delete("/transactions/{transaction_id}")
async def delete_transaction(
    transaction_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        await transaction_service.delete_transaction(db, user.id, transaction_id)
    except TransactionNotFoundError:
        raise HTTPException(status_code=404, detail="Transaction not found")
    return {"status": "deleted", "id": transaction_id}


class BulkDeleteRequest(BaseModel):
    transaction_ids: list[Annotated[str, Field(max_length=64)]] = Field(max_length=1000)


@router.put("/transactions/{transaction_id}/splits", response_model=list[SplitOut])
async def put_splits(
    transaction_id: str,
    body: SplitsIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Split a transaction into two or more allocations (category, amount, note), replacing any earlier
    split. The amounts are positive parts that must add up to the transaction's amount to the cent (422
    otherwise); statistics and budgets then count the parts instead of the transaction's own category."""
    return await transaction_splits.set_splits(db, user.id, transaction_id, body.parts)


@router.delete("/transactions/{transaction_id}/splits")
async def delete_splits(
    transaction_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Undo a split: the transaction counts in its own category again."""
    await transaction_splits.clear_splits(db, user.id, transaction_id)
    return {"status": "deleted", "id": transaction_id}


@router.post("/transactions/bulk-delete")
async def bulk_delete_transactions(
    body: BulkDeleteRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    deleted = await transaction_service.bulk_delete_transactions(db, user.id, body.transaction_ids)
    return {"status": "ok", "deleted": deleted}


# --- Categories ---
@router.get("/categories", response_model=list[CategoryResponse])
async def list_categories(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await transaction_service.list_categories(db, user.id)


@router.post("/categories", response_model=CategoryResponse)
async def create_category(
    body: CategoryCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await transaction_service.create_category(db, user.id, body)


@router.patch("/categories/{category_id}", response_model=CategoryResponse)
async def update_category(
    category_id: str,
    body: CategoryUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Rename a category or change its icon, colour or data hue (`color_index`, 0 to 5)."""
    return await transaction_service.update_category(db, user.id, category_id, body)
