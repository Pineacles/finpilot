"""Agent API: card bills and their check (read only; resolving a mismatch is the user's decision)."""

from typing import Annotated, Literal

from fastapi import APIRouter, Query

from app.api.endpoints.agent._common import Db, Paging, Read
from app.schemas.agent import CardBill, Page
from app.services import card_statements

router = APIRouter(tags=["agent-cards"])


@router.get("/cards/statements", response_model=Page[CardBill], summary="Card bills with their check")
async def list_card_statements(
    ctx: Read,
    db: Db,
    page: Paging,
    card_id: Annotated[str | None, Query(description="Only the bills of this card account")] = None,
    status: Literal["matched", "mismatch", "manual"] | None = None,
) -> Page[CardBill]:
    """Bills newest first (bill date, then id). `matched`: the purchases add up to the bill;
    `mismatch`: they do not (`difference`, `explanation`); `manual`: the user accepted it."""
    rows, total = await card_statements.list_all_statements(
        db, ctx.user_id, card_id=card_id, status=status, limit=page.limit, offset=page.offset
    )
    return Page.of([CardBill.model_validate(r) for r in rows], total, page.limit, page.offset)
