"""Endpoints for recategorizing transactions."""

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import get_current_user
from app.core.database import get_db
from app.models.user import User
from app.schemas.categorize import AICategorizeResponse, BulkCategorizeResponse, ManualCategorizeResponse
from app.services import ai_categorize as ai_categorize_service
from app.services import transaction_service

router = APIRouter(prefix="/api/dashboard", tags=["categorize"])


class ManualCategorize(BaseModel):
    transaction_id: str
    category_id: str
    apply_to_all: bool = True  # Apply to all transactions with same merchant
    new_merchant: str | None = None  # Rename merchant across all matching transactions


class AICategorizeRequest(BaseModel):
    transaction_ids: list[Annotated[str, Field(max_length=64)]] = Field(max_length=1000)
    custom_prompt: str | None = Field(default=None, max_length=2000)


@router.post("/categorize/manual", response_model=ManualCategorizeResponse, response_model_exclude_none=True)
async def manual_categorize(
    body: ManualCategorize,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await transaction_service.categorize_manually(
        db,
        user.id,
        body.transaction_id,
        body.category_id,
        apply_to_all=body.apply_to_all,
        new_merchant=body.new_merchant,
    )


class BulkManualCategorize(BaseModel):
    transaction_ids: list[Annotated[str, Field(max_length=64)]] = Field(max_length=1000)
    category_id: str = Field(max_length=64)


@router.post("/categorize/bulk-manual", response_model=BulkCategorizeResponse)
async def bulk_manual_categorize(
    body: BulkManualCategorize,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    # includes classifier retraining
    count = await transaction_service.bulk_categorize(db, user.id, body.transaction_ids, body.category_id)
    return {"status": "ok", "updated": count}


@router.post("/categorize/ai", response_model=AICategorizeResponse)
async def ai_categorize(
    body: AICategorizeRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Send transactions to the user's configured AI backend for categorization."""
    return await ai_categorize_service.categorize_by_ids(
        db, user.id, body.transaction_ids, body.custom_prompt
    )
