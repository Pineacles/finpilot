"""Portfolio, selected holding: the holding card data and editing or deleting one trade.

Browser session only. Valuation, the price series and the trade log live in `app.services.portfolio`.
"""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import get_current_user
from app.core.database import get_db
from app.models.user import User
from app.schemas.holding import HoldingDetail, RangeKey, TradeUpdate, TradeUpdateResponse
from app.services.portfolio import holding, trade_log
from app.services.portfolio.errors import TradeNotFoundError
from app.services.portfolio.ledger import NegativePositionError
from app.services.user_time import get_base_currency

router = APIRouter(prefix="/api/dashboard/portfolio", tags=["portfolio"])


@router.get("/holdings/{symbol}", response_model=HoldingDetail)
async def get_holding(
    symbol: str,
    range: RangeKey = Query(default="1M", description="price series: 1D, 1W, 1M, 1Y or ALL"),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """One holding for the selected-holding card: units, value, average cost, cost basis, P/L,
    today's change, weight, dividends, the price series of `range` and its trades and dividends for
    the chart markers. A series the price feed cannot fill comes back from your own trade prices,
    flagged `sparse` with a `note`."""
    return await holding.holding_detail(db, user.id, symbol, range)


@router.patch("/trades/{trade_id}", response_model=TradeUpdateResponse)
async def update_trade(
    trade_id: str,
    body: TradeUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Edit one trade; the position and the cash are recomputed from the trade log. An edit that
    would sell shares that were never held is refused (409) and changes nothing."""
    updates: dict[str, Any] = body.model_dump(exclude_unset=True, exclude_none=True)
    if "date" in updates:
        updates["date"] = updates["date"].isoformat()
    try:
        txn = await trade_log.update_trade(db, user.id, trade_id, updates)
    except TradeNotFoundError:
        raise HTTPException(status_code=404, detail="Trade not found")
    except NegativePositionError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    base = await get_base_currency(db, user.id)
    return trade_log.trade_view(txn, await trade_log.get_fx_rates_for_trades([txn], base))


@router.delete("/trades/{trade_id}")
async def delete_trade(
    trade_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Delete one trade; the position and the cash are recomputed from what is left. Refused (409)
    when a later sell depended on it."""
    try:
        await trade_log.delete_trade(db, user.id, trade_id)
    except TradeNotFoundError:
        raise HTTPException(status_code=404, detail="Trade not found")
    except NegativePositionError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return {"status": "deleted", "id": trade_id}
