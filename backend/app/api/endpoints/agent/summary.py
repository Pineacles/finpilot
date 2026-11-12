"""Agent API: the financial summary."""

from typing import Annotated

from fastapi import APIRouter, Query

from app.api.endpoints.agent._common import Db, Read, parse_month
from app.schemas.agent import AgentOverview
from app.schemas.summary import FinancialSummary
from app.services import summary
from app.services.agent import overview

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


@router.get("/overview", response_model=AgentOverview, summary="Everything to start with, in one call")
async def get_overview(
    ctx: Read,
    db: Db,
    month: Annotated[str | None, Query(description="YYYY-MM; the current month when left out")] = None,
    latest: Annotated[
        int, Query(ge=1, le=overview.LATEST_MAX, description="How many of the latest transactions to include")
    ] = overview.LATEST_DEFAULT,
) -> AgentOverview:
    """One call for "how am I doing": the month's income and spending with its pace against the same
    elapsed days of the previous three months, last year and the budgets; every budget as ok, watch or
    over; what each card owes split into booked, pending and estimated with the next bill date; what
    waits (review items by kind, missing statements, a failing mail connection); the latest
    transactions with their status; net worth and portfolio value with their change; and how far each
    account is proven complete (`complete_through`). Every number carries the `filter` that lists its rows."""
    return await overview.build(db, ctx.user_id, parse_month(month) if month else None, latest)
