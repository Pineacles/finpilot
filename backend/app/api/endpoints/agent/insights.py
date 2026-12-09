"""Agent API: portfolio allocation and performance, net worth history and money signals (all read only)."""

from typing import Annotated

from fastapi import APIRouter, Query

from app.api.endpoints.agent._common import Db, Read
from app.schemas.agent import NetWorthHistory, PortfolioAllocation, PortfolioPerformance, SignalsResponse
from app.services.agent import advisor_reads, signals

router = APIRouter(tags=["agent-insights"])


@router.get("/portfolio/allocation", response_model=PortfolioAllocation, summary="Portfolio allocation")
async def portfolio_allocation(ctx: Read, db: Db) -> PortfolioAllocation:
    """The holdings grouped by asset type, by the currency they are quoted in and by holding, with value in
    the base currency and weight of the invested value (cash is reported apart). Same valuation as the
    dashboard, so the same stale-price and missing-rate `warnings`."""
    return await advisor_reads.allocation(db, ctx.user_id)


@router.get("/portfolio/performance", response_model=PortfolioPerformance, summary="Portfolio performance")
async def portfolio_performance(
    ctx: Read,
    db: Db,
    timeline: Annotated[
        bool, Query(description="Also return the value timeline, at most 120 points")
    ] = False,
) -> PortfolioPerformance:
    """Change over 1m, 3m, 6m, year to date, 1y and all time from the dashboard's value timeline: value
    then and now, net contributions, the gain without deposits and its percentage. A period longer than
    the history is left out. With `timeline=true` the sampled timeline (date, value, cost, pnl) comes too."""
    return await advisor_reads.performance(db, ctx.user_id, with_timeline=timeline)


@router.get("/net-worth/history", response_model=NetWorthHistory, summary="Monthly net worth history")
async def net_worth_history(
    ctx: Read,
    db: Db,
    months: Annotated[int, Query(ge=1, le=120, description="How many months, newest last")] = 24,
) -> NetWorthHistory:
    """The last day with data of each month from the dashboard's net worth series: portfolio, bank, cash,
    card (negative: owed) and held accounts, and the change from the month before. The current month is
    marked `running`."""
    return await advisor_reads.net_worth_history(db, ctx.user_id, months)


@router.get("/signals", response_model=SignalsResponse, summary="Money signals worth raising")
async def money_signals(ctx: Read, db: Db) -> SignalsResponse:
    """Poll this to raise things unprompted. Kinds: `budget_near_limit` (80 % or more) and `budget_exceeded`
    with days left; `price_change` (a tracked recurring payment last paid at another amount);
    `new_subscription` (detected, not tracked, still running); `large_payment` (the monthly review's rule over
    the last 14 days); `income_missing` (salary not in by its usual day); `low_balance` (bank balance minus
    tracked bills due within 10 days under zero or under a 100 buffer). Each has a stable `key` (remember
    it to avoid raising the same thing twice), a `severity`, one sentence and the `ids` to drill into. A part
    with nothing to say is absent; the list can be empty. Changes nothing."""
    return await signals.collect(db, ctx.user_id)
