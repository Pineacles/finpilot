"""Agent API: the financial summary."""

from typing import Annotated

from fastapi import APIRouter, Query

from app.api.endpoints.agent._common import Db, Read, parse_month
from app.schemas.summary import FinancialSummary
from app.services import summary

router = APIRouter(tags=["agent-summary"])


@router.get("/summary", response_model=FinancialSummary, summary="Financial summary of a month")
async def get_summary(
    ctx: Read,
    db: Db,
    month: Annotated[str | None, Query(description="YYYY-MM; the current month when left out")] = None,
) -> FinancialSummary:
    """Income, expenses, top categories, budgets, bills due within 14 days, balances and the number
    of open review items. The totals equal the dashboard's; `next` points at the detail routes."""
    return await summary.financial_summary(db, ctx.user_id, parse_month(month) if month else None)
