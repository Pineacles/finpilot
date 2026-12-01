"""Backfilled snapshots: history from the value timeline, never over an existing day."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select

from app.models.portfolio import PortfolioSnapshot
from app.services.portfolio import snapshots
from tests.fixtures.users import ensure_user


def _point(day: str, value: str):
    return {"date": day, "value": Decimal(value), "cost": Decimal("100"), "pnl": Decimal(value) - 100,
            "trades": None, "fx_fallback": False}  # fmt: skip


async def test_backfill_adds_missing_days_once_and_keeps_existing(db, user_id, monkeypatch):
    await ensure_user(db, user_id)
    db.add(PortfolioSnapshot(user_id=user_id, total_value=Decimal("555"), total_cost=Decimal("1"),
                             total_pnl=Decimal("1"), snapshot_date=date(2026, 4, 2), currency="CHF",
                             written_by="job"))  # fmt: skip
    await db.flush()

    async def timeline(_db, _uid):
        return [_point("2026-04-01", "100"), _point("2026-04-02", "110"), _point("2026-04-03", "120")]

    monkeypatch.setattr(snapshots, "build_value_timeline", timeline)
    assert await snapshots.backfill_snapshots(db, user_id) == 2
    assert await snapshots.backfill_snapshots(db, user_id) == 0
    rows = (
        (await db.execute(select(PortfolioSnapshot).order_by(PortfolioSnapshot.snapshot_date)))
        .scalars()
        .all()
    )
    assert [(r.snapshot_date.isoformat(), r.total_value, r.written_by) for r in rows] == [
        ("2026-04-01", Decimal("100.00"), "manual"),
        ("2026-04-02", Decimal("555.00"), "job"),
        ("2026-04-03", Decimal("120.00"), "manual"),
    ]


async def test_backfill_without_trades_adds_nothing(db, user_id, monkeypatch):
    await ensure_user(db, user_id)

    async def empty(_db, _uid):
        return []

    monkeypatch.setattr(snapshots, "build_value_timeline", empty)
    assert await snapshots.backfill_snapshots(db, user_id) == 0
