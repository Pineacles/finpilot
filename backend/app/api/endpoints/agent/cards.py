"""Agent API: card bills and their check (read only; resolving a mismatch is the user's decision)."""

from typing import Annotated, Literal

from fastapi import APIRouter, Query

from app.api.endpoints.agent._common import Db, Paging, Read
from app.schemas.agent import AgentCard, CardBill, Page
from app.services import card_statements
from app.services.agent import overview
from app.services.agent.paging import slice_page
from app.services.user_time import user_today

router = APIRouter(tags=["agent-cards"])


@router.get("/cards", response_model=Page[AgentCard], summary="Cards with what is owed")
async def list_cards(ctx: Read, db: Db, page: Paging) -> Page[AgentCard]:
    """Active card accounts by name (then id). `owed` = `owed_booked` + `owed_pending`; `owed_estimated`
    is the part of the pending amount that is only an estimate (a foreign-currency notification waiting
    for its statement line). `pending_filter` and `estimated_filter` are query parameters for
    `GET /transactions` that list the rows behind the pending and estimated amounts. `next_bill_date` is
    the last bill's day one month on (null before the first bill)."""
    cards = await overview.card_lines(db, ctx.user_id, await user_today(db, ctx.user_id))
    return slice_page(cards, page.limit, page.offset)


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
