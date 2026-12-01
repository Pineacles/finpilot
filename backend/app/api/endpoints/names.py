"""The names check: fix a merchant name or category once for every line of a shop."""

from typing import Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import get_current_user
from app.core.database import get_db
from app.models.user import User
from app.schemas.trips import (
    NameCategory,
    NameCheckIn,
    NameMerge,
    NameRename,
    NameResult,
    NamesResponse,
    NameTransaction,
)
from app.services import names

router = APIRouter(prefix="/api/dashboard/names", tags=["names"])


@router.get("", response_model=NamesResponse)
async def list_names(
    show: Literal["unchecked", "loose", "uncategorised", "all"] = "unchecked",
    category_id: str | None = None,
    search: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0, le=100_000),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await names.list_names(
        db, user.id, show=show, category_id=category_id, search=search, limit=limit, offset=offset
    )


@router.get("/transactions", response_model=list[NameTransaction])
async def row_transactions(
    key: str = Query(max_length=255),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await names.row_transactions(db, user.id, key)


@router.post("/rename", response_model=NameResult)
async def rename(
    body: NameRename, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    return await names.rename(
        db,
        user.id,
        key=body.key,
        transaction_ids=body.transaction_ids,
        merchant_name=body.merchant_name,
        overwrite_user_set=body.overwrite_user_set,
    )


@router.post("/category", response_model=NameResult)
async def set_category(
    body: NameCategory, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    return await names.set_category(
        db,
        user.id,
        key=body.key,
        transaction_ids=body.transaction_ids,
        category_id=body.category_id,
        overwrite_user_set=body.overwrite_user_set,
    )


@router.post("/merge", response_model=NameResult)
async def merge(body: NameMerge, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await names.merge(
        db,
        user.id,
        from_key=body.from_key,
        into_key=body.into_key,
        overwrite_user_set=body.overwrite_user_set,
    )


@router.post("/check")
async def check(
    body: NameCheckIn, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    return {"updated": await names.mark_checked(db, user.id, body.keys, body.checked)}
