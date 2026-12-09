"""Agent API: categories (list, create)."""

from fastapi import APIRouter, status

from app.api.endpoints.agent._common import Db, Paging, Read, Write
from app.schemas.agent import AgentCategoryCreate, CategoryWrite, Page
from app.schemas.finance import CategoryResponse
from app.services import transaction_service
from app.services.agent import category_ops
from app.services.agent.idempotency import run_once
from app.services.agent.paging import slice_page

router = APIRouter(tags=["agent-categories"])


@router.get("/categories", response_model=Page[CategoryResponse], summary="List categories")
async def list_categories(ctx: Read, db: Db, page: Paging) -> Page[CategoryResponse]:
    """Categories by name (then id) with their parent; `type` is income, expense or transfer.
    Transfer categories are left out of income and spending."""
    rows = await transaction_service.list_categories(db, ctx.user_id)
    return slice_page([CategoryResponse.model_validate(r) for r in rows], page.limit, page.offset)


@router.post(
    "/categories",
    response_model=CategoryWrite,
    status_code=status.HTTP_201_CREATED,
    summary="Create a category",
)
async def create_category(body: AgentCategoryCreate, ctx: Write, db: Db) -> dict[str, object]:
    """Create an expense or income category (`parent_id`: one of the user's own categories of the same
    type). Colour and order are set like in the dashboard. A name that exists already (any case) is 409 and
    the message carries the existing id: use that one. Audited; returns an `undo_token` (see `POST /undo`,
    which deletes it again while nothing refers to it); honours `Idempotency-Key`."""
    return await run_once(db, ctx, ctx.fingerprint(body), lambda: category_ops.create(db, ctx.actor, body))
