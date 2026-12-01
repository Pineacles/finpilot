"""Persisted portfolio snapshots: written by a job, read for the history chart."""

from datetime import date, timedelta
from typing import Any

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.money import quantize_to
from app.models.portfolio import PortfolioSnapshot, StockPosition
from app.services.portfolio.timeline import build_value_timeline
from app.services.portfolio.valuation import build_holdings_payload
from app.services.user_time import get_base_currency, user_today


async def write_snapshot(
    db: AsyncSession, user_id: str, *, written_by: str = "job"
) -> PortfolioSnapshot | None:
    """Value the user's portfolio now and upsert today's all-accounts snapshot,
    dated in the user's timezone. Returns None when the user holds no positions.

    Reading the portfolio never calls this: a scheduled job does.
    """
    result = await db.execute(select(StockPosition).where(StockPosition.user_id == user_id))
    positions = list(result.scalars().all())
    if not positions:
        return None

    base = await get_base_currency(db, user_id)
    payload = await build_holdings_payload(db, user_id, positions)
    snap_date = await user_today(db, user_id)
    snap_value = quantize_to(payload["total_value"] + payload["cash_balance"], "0.01")
    snap_cost = quantize_to(payload["total_cost"], "0.01")
    snap_pnl = quantize_to(payload["total_pnl"], "0.01")

    existing = await db.execute(
        select(PortfolioSnapshot).where(
            and_(
                PortfolioSnapshot.user_id == user_id,
                PortfolioSnapshot.account_id.is_(None),
                PortfolioSnapshot.snapshot_date == snap_date,
            )
        )
    )
    snap = existing.scalar_one_or_none()
    if snap:
        snap.total_value = snap_value
        snap.total_cost = snap_cost
        snap.total_pnl = snap_pnl
    else:
        snap = PortfolioSnapshot(
            user_id=user_id,
            total_value=snap_value,
            total_cost=snap_cost,
            total_pnl=snap_pnl,
            snapshot_date=snap_date,
            currency=base,
            written_by=written_by,
        )
        db.add(snap)
    await db.commit()
    return snap


async def get_portfolio_history(db: AsyncSession, user_id: str, days: int = 90) -> list[dict[str, Any]]:
    since = (await user_today(db, user_id)) - timedelta(days=days)
    result = await db.execute(
        select(PortfolioSnapshot)
        .where(and_(PortfolioSnapshot.user_id == user_id, PortfolioSnapshot.snapshot_date >= since))
        .order_by(PortfolioSnapshot.snapshot_date)
    )
    return [
        {"date": s.snapshot_date.isoformat(), "value": s.total_value, "pnl": s.total_pnl}
        for s in result.scalars().all()
    ]


async def backfill_snapshots(db: AsyncSession, user_id: str) -> int:
    """Fill the all-accounts history from the trade log and historical prices, for days that have
    no snapshot. Without it the net-worth line is flat at zero for the portfolio until the first
    daily job ran, then steps up by the whole portfolio on one day. Existing snapshots are never
    changed; each new row is marked as written by hand. Returns the number of rows added."""
    timeline = await build_value_timeline(db, user_id)
    if not timeline:
        return 0
    have = set(
        (
            await db.execute(
                select(PortfolioSnapshot.snapshot_date).where(
                    PortfolioSnapshot.user_id == user_id, PortfolioSnapshot.account_id.is_(None)
                )
            )
        )
        .scalars()
        .all()
    )
    base = await get_base_currency(db, user_id)
    added = 0
    for point in timeline:
        day = date.fromisoformat(point["date"])
        if day in have:
            continue
        db.add(
            PortfolioSnapshot(
                user_id=user_id,
                total_value=point["value"],
                total_cost=point["cost"],
                total_pnl=point["pnl"],
                snapshot_date=day,
                currency=base,
                written_by="manual",
            )
        )
        added += 1
    await db.commit()
    return added
