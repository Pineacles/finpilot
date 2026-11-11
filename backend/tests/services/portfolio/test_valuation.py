"""Valuation never writes a snapshot on read; write_snapshot is the one writer."""

from __future__ import annotations

import datetime as dt
from unittest.mock import patch

from sqlalchemy import func, select

from app.models.account import Account
from app.models.portfolio import PortfolioSnapshot, Quote, StockPosition
from app.services.portfolio import snapshots, valuation


async def _seed_position(db, user_id: str) -> None:
    acct = Account(user_id=user_id, name="Portfolio", kind="broker", currency="USD")
    db.add(acct)
    await db.flush()
    db.add(
        StockPosition(
            user_id=user_id,
            account_id=acct.id,
            symbol="AAPL",
            name="AAPL",
            quantity=2,
            avg_cost_price=90,
            currency="USD",
        )
    )
    now = dt.datetime.now(dt.UTC)
    db.add(Quote(symbol="AAPL", price=100, currency="USD", as_of=now, fetched_at=now))
    await db.commit()


async def _snapshot_count(db) -> int:
    return (await db.execute(select(func.count()).select_from(PortfolioSnapshot))).scalar_one()


async def test_get_portfolio_writes_no_snapshot(db, user_id):
    await _seed_position(db, user_id)

    with (
        patch("app.services.portfolio.valuation.get_quotes_batch", return_value={}),
        patch("app.services.portfolio.valuation.get_fx_rate", return_value=1.0),
        patch("app.services.portfolio.valuation.get_history", return_value=[]),
    ):
        result = await valuation.get_portfolio(db, user_id)

    assert result["positions_count"] == 1
    assert await _snapshot_count(db) == 0


async def test_write_snapshot_upserts_one_row_per_day(db, user_id):
    await _seed_position(db, user_id)

    with (
        patch("app.services.portfolio.valuation.get_quotes_batch", return_value={}),
        patch("app.services.portfolio.valuation.get_fx_rate", return_value=1.0),
        patch("app.services.portfolio.valuation.get_history", return_value=[]),
    ):
        first = await snapshots.write_snapshot(db, user_id)
        second = await snapshots.write_snapshot(db, user_id)

    assert first is not None
    assert second is not None
    assert first.written_by == "job"
    assert float(first.total_value) == 200.0
    assert await _snapshot_count(db) == 1


async def test_write_snapshot_without_positions_writes_nothing(db, user_id):
    assert await snapshots.write_snapshot(db, user_id) is None
    assert await _snapshot_count(db) == 0
