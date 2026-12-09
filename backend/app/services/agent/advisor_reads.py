"""Agent reads for an adviser: portfolio allocation and performance, and the monthly net worth history.

Nothing here has numbers of its own: allocation groups the dashboard's valuation (`valuation.get_portfolio`),
performance reads the dashboard's value timeline (`timeline.build_value_timeline`) at fixed distances, and the
net worth history keeps the last day of each month of the dashboard's net worth series (`stats_trend`).
"""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from decimal import Decimal
from typing import Any

from dateutil.relativedelta import relativedelta
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.money import ZERO, quantize_to, to_decimal
from app.schemas.agent import (
    AllocationSlice,
    NetWorthHistory,
    NetWorthMonth,
    PerformancePeriod,
    PortfolioAllocation,
    PortfolioPerformance,
    TimelinePoint,
)
from app.services import stats_trend
from app.services.portfolio import timeline as timeline_svc
from app.services.portfolio import valuation
from app.services.user_time import get_base_currency, user_today

TIMELINE_MAX_POINTS = 120
_PERIODS: tuple[tuple[str, relativedelta | None], ...] = (
    ("1m", relativedelta(months=1)),
    ("3m", relativedelta(months=3)),
    ("6m", relativedelta(months=6)),
    ("1y", relativedelta(years=1)),
)


def _slices(rows: list[tuple[str, str, Decimal]], total: Decimal) -> list[AllocationSlice]:
    grouped: dict[str, list[Any]] = defaultdict(lambda: [ZERO, 0, ""])
    for key, label, value in rows:
        entry = grouped[key]
        entry[0] += value
        entry[1] += 1
        entry[2] = label
    out = [
        AllocationSlice(
            key=key,
            label=label,
            value=quantize_to(value, "0.01"),
            weight_pct=quantize_to(value / total * 100, "0.01") if total > 0 else ZERO,
            holdings=count,
        )
        for key, (value, count, label) in grouped.items()
    ]
    out.sort(key=lambda s: (-s.value, s.key))
    return out


async def allocation(db: AsyncSession, user_id: str) -> PortfolioAllocation:
    p = await valuation.get_portfolio(db, user_id)
    positions = p["positions"]
    total = sum((to_decimal(x["market_value"]) for x in positions), ZERO)
    by_type = [(x["asset_type"], x["asset_type"], to_decimal(x["market_value"])) for x in positions]
    by_ccy = [(x["currency"], x["currency"], to_decimal(x["market_value"])) for x in positions]
    by_holding = [(x["symbol"], x["name"] or x["symbol"], to_decimal(x["market_value"])) for x in positions]
    return PortfolioAllocation(
        base_currency=p["base_currency"],
        invested_value=quantize_to(total, "0.01"),
        cash_balance=p["cash_balance"],
        by_asset_type=_slices(by_type, total),
        by_currency=_slices(by_ccy, total),
        by_holding=_slices(by_holding, total),
        warnings=list(p.get("warnings", [])),
    )


def _sample(points: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if len(points) <= TIMELINE_MAX_POINTS:
        return points
    step = (len(points) - 1) / (TIMELINE_MAX_POINTS - 1)
    keep = sorted({round(i * step) for i in range(TIMELINE_MAX_POINTS)} | {len(points) - 1})
    return [points[i] for i in keep]


def _period(name: str, start: dict[str, Any], end: dict[str, Any]) -> PerformancePeriod:
    v0, v1 = to_decimal(start["value"]), to_decimal(end["value"])
    c0, c1 = to_decimal(start["cost"]), to_decimal(end["cost"])
    p0, p1 = to_decimal(start["pnl"]), to_decimal(end["pnl"])
    contributions = c1 - c0
    base = v0 + max(contributions, ZERO)
    return PerformancePeriod(
        period=name,
        from_date=start["date"],
        to_date=end["date"],
        value_start=quantize_to(v0, "0.01"),
        value_end=quantize_to(v1, "0.01"),
        value_change=quantize_to(v1 - v0, "0.01"),
        net_contributions=quantize_to(contributions, "0.01"),
        pnl_change=quantize_to(p1 - p0, "0.01"),
        pnl_change_pct=quantize_to((p1 - p0) / base * 100, "0.01") if base > 0 else None,
    )


async def performance(db: AsyncSession, user_id: str, *, with_timeline: bool) -> PortfolioPerformance:
    points = await timeline_svc.build_value_timeline(db, user_id)
    base = await get_base_currency(db, user_id)
    if not points:
        return PortfolioPerformance(
            base_currency=base,
            first_date=None,
            last_date=None,
            periods=[],
            timeline=[],
            timeline_points_total=0,
        )
    today = await user_today(db, user_id)
    end = points[-1]
    first = points[0]
    wanted: list[tuple[str, dt.date | None]] = [(n, today - delta) for n, delta in _PERIODS if delta]
    wanted.insert(3, ("ytd", dt.date(today.year, 1, 1)))
    periods: list[PerformancePeriod] = []
    for name, since in wanted:
        assert since is not None
        if first["date"] > since.isoformat():
            continue  # the history does not reach back that far: no period rather than a short one
        start = max((p for p in points if p["date"] <= since.isoformat()), key=lambda p: p["date"])
        if start is not end:
            periods.append(_period(name, start, end))
    if first is not end:
        periods.append(_period("all", first, end))
    shown = _sample(points) if with_timeline else []
    return PortfolioPerformance(
        base_currency=base,
        first_date=first["date"],
        last_date=end["date"],
        periods=periods,
        timeline=[
            TimelinePoint(date=p["date"], value=p["value"], cost=p["cost"], pnl=p["pnl"]) for p in shown
        ],
        timeline_points_total=len(points),
    )


async def net_worth_history(db: AsyncSession, user_id: str, months: int) -> NetWorthHistory:
    today = await user_today(db, user_id)
    days = min(months * 31, stats_trend.MAX_DAYS)
    series = await stats_trend.net_worth_series(db, user_id, days)
    last_of: dict[str, dict[str, Any]] = {}
    for point in series["points"]:  # oldest first: the last one of a month wins
        last_of[point["date"][:7]] = point
    keys = sorted(last_of)[-months:]
    out: list[NetWorthMonth] = []
    previous: Decimal | None = None
    for key in keys:
        p = last_of[key]
        worth = to_decimal(p["net_worth"])
        out.append(
            NetWorthMonth(
                month=key,
                date=p["date"],
                net_worth=p["net_worth"],
                portfolio=p["portfolio"],
                bank=p["bank"],
                cash=p["cash"],
                card=p["card"],
                held=p.get("held", ZERO),
                change=quantize_to(worth - previous, "0.01") if previous is not None else None,
                running=key == today.strftime("%Y-%m"),
            )
        )
        previous = worth
    return NetWorthHistory(currency=series["currency"], first_snapshot=series["first_snapshot"], months=out)
