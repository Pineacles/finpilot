"""Agent API: the financial summary."""

from typing import Annotated, Literal

from fastapi import APIRouter, Query

from app.api.endpoints.agent._common import Db, Read, parse_month
from app.schemas.agent import AgentOverview
from app.schemas.category_averages import CategoryAveragesResponse
from app.schemas.summary import FinancialSummary
from app.services import category_averages, summary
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


@router.get(
    "/category-averages",
    response_model=CategoryAveragesResponse,
    summary="Average spending (or income) per category over the last full months",
)
async def get_category_averages(
    ctx: Read,
    db: Db,
    months: Annotated[
        int,
        Query(
            ge=1,
            le=category_averages.MAX_MONTHS,
            description="Full calendar months to average over (3, 6 or 12)",
        ),
    ] = category_averages.DEFAULT_MONTHS,
    kind: Annotated[Literal["expense", "income"], Query(description="Spending or income")] = "expense",
) -> CategoryAveragesResponse:
    """Per category: monthly average, median month, lowest and highest month, last full month, the
    running month so far, share of the total, number of payments and the per-month series. A parent
    reports its own lines (`own`) and a rolled-up `total`; its children are listed under it. Also the
    budget set on the category and `suggested_budget` (the median month rounded up to a step of 5
    under 100, 10 under 500, 50 above) as a defensible number to plan with. Same rules as the summary:
    transfers and settlements are out, splits count through their parts, refunds reduce spending."""
    return await category_averages.category_averages(db, ctx.user_id, months=months, kind=kind)
