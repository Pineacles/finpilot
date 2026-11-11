"""Public share view of a portfolio (unauthenticated, read-only)."""

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.money import ZERO
from app.models.portfolio import StockPosition
from app.services.portfolio.valuation import build_holdings_payload
from app.services.user_time import get_base_currency


async def get_public_portfolio(db: AsyncSession, user_id: str) -> dict[str, Any]:
    """Same valuation core as get_portfolio, shaped for the unauthenticated
    public share view (no net_deposits, no snapshot persistence)."""
    result = await db.execute(select(StockPosition).where(StockPosition.user_id == user_id))
    positions = result.scalars().all()

    base = await get_base_currency(db, user_id)

    if not positions:
        return {
            "total_value": ZERO,
            "total_cost": ZERO,
            "total_pnl": ZERO,
            "total_pnl_pct": ZERO,
            "cash_balance": ZERO,
            "base_currency": base,
            "positions_count": 0,
            "positions": [],
            "warnings": [],
        }

    payload = await build_holdings_payload(db, user_id, positions)
    return {
        **payload,
        "base_currency": base,
        "positions_count": len(payload["positions"]),
    }
