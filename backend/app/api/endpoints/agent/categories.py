"""Agent API: categories."""

from fastapi import APIRouter

from app.api.endpoints.agent._common import Db, Paging, Read
from app.schemas.agent import Page
from app.schemas.finance import CategoryResponse
from app.services import transaction_service
from app.services.agent.paging import slice_page

router = APIRouter(tags=["agent-categories"])


@router.get("/categories", response_model=Page[CategoryResponse], summary="List categories")
async def list_categories(ctx: Read, db: Db, page: Paging) -> Page[CategoryResponse]:
    """Categories by name (then id) with their parent; `type` is income, expense or transfer.
    Transfer categories are left out of income and spending."""
    rows = await transaction_service.list_categories(db, ctx.user_id)
    return slice_page([CategoryResponse.model_validate(r) for r in rows], page.limit, page.offset)
