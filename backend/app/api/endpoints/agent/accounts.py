"""Agent API: accounts (read only). Balances, anchors and settlement setup are changed by the user."""

from fastapi import APIRouter

from app.api.endpoints.agent._common import Db, Paging, Read
from app.schemas.agent import Page
from app.schemas.dashboard import AccountOut
from app.services import accounts as account_service
from app.services.agent.paging import slice_page

router = APIRouter(tags=["agent-accounts"])


@router.get("/accounts", response_model=Page[AccountOut], summary="List accounts with balances")
async def list_accounts(ctx: Read, db: Db, page: Paging) -> Page[AccountOut]:
    """Accounts by name (then id) with `currency`, `booked_balance` (booked rows) and
    `available_balance` (booked plus pending). For cards `owed` is minus the available balance."""
    rows = await account_service.list_accounts_with_balances(db, ctx.user_id)
    return slice_page([AccountOut.model_validate(r) for r in rows], page.limit, page.offset)
