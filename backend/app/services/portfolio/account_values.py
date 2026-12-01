"""What each broker account is worth: its holdings at market plus its cash, in the base currency.

A broker's rows in the ledger are not its balance (money paid in is a transfer from the bank, its
holdings are positions), so the accounts lists ask here. An account without positions has no value
yet (None) rather than a misleading zero."""

from collections.abc import Sequence
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.money import ZERO
from app.models.portfolio import StockPosition
from app.services.portfolio.valuation import build_holdings_payload


def values_from_payload(
    payload: dict[str, Any], positions: Sequence[StockPosition], broker_ids: Sequence[str]
) -> dict[str, Decimal | None]:
    market = {p["id"]: p["market_value"] for p in payload["positions"]}
    out: dict[str, Decimal | None] = {}
    for account_id in broker_ids:
        mine = [p for p in positions if p.account_id == account_id]
        if not mine:
            out[account_id] = None
            continue
        total = ZERO
        for p in mine:
            total += p.quantity if p.symbol == "CASH" else market.get(p.id, ZERO)
        out[account_id] = total
    return out


async def broker_values(
    db: AsyncSession, user_id: str, broker_ids: Sequence[str]
) -> dict[str, Decimal | None]:
    if not broker_ids:
        return {}
    positions = list(
        (await db.execute(select(StockPosition).where(StockPosition.user_id == user_id))).scalars().all()
    )
    payload = await build_holdings_payload(db, user_id, positions)
    return values_from_payload(payload, positions, broker_ids)
