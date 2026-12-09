"""Portfolio endpoints: positions, trades, cash, live prices, charts.

Business logic (valuation, trade execution, CRUD) lives in
app.services.portfolio; this router just parses/validates requests,
calls the service, and shapes HTTP responses/errors.
"""

import secrets

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import get_current_user
from app.core.database import get_db
from app.core.money import ZERO, MoneyIn, PriceIn, QtyIn
from app.models.portfolio import StockPosition
from app.models.user import User
from app.schemas.holding import PortfolioWithHolding, RangeKey
from app.schemas.portfolio import (
    ClassificationOut,
    PortfolioHistoryPoint,
    PublicShareStatusResponse,
    TradeExecutionResponse,
    TradeHistoryItem,
    ValueTimelinePoint,
)
from app.services.market.prices import get_history
from app.services.portfolio import holding as holding_svc
from app.services.portfolio import positions as position_svc
from app.services.portfolio import snapshots as snapshot_svc
from app.services.portfolio import timeline as timeline_svc
from app.services.portfolio import trade_log
from app.services.portfolio import trades as trade_svc
from app.services.portfolio import valuation as valuation_svc
from app.services.portfolio.errors import (
    CurrencyMismatchError,
    FxRateUnavailableError,
    InsufficientCashError,
    InsufficientSharesError,
    InvalidTickerError,
    PositionNotFoundError,
    suggest_ticker_suffix,
)
from app.services.user_time import get_base_currency

router = APIRouter(prefix="/api/dashboard/portfolio", tags=["portfolio"])


# ── Schemas ──────────────────────────────────────────────────────


class TradeRequest(BaseModel):
    symbol: str
    type: str = "buy"  # buy | sell | deposit | withdraw
    quantity: QtyIn
    price: PriceIn = ZERO  # price per share (0 for cash deposit/withdraw)
    currency: str = "USD"
    date: str | None = None  # ISO date, defaults to today
    fees: MoneyIn = ZERO
    deduct_from_cash: bool = True  # Automatically adjust cash balance
    confirm_currency: bool = False  # true = "yes, use the quote's currency" after a 422 currency_mismatch


class UpdatePosition(BaseModel):
    quantity: QtyIn | None = None
    avg_cost_price: PriceIn | None = None
    color_index: int | None = Field(default=None, ge=0, le=5)  # data hue of this holding


# ── Portfolio overview with live prices ──────────────────────────


@router.get("", response_model=PortfolioWithHolding)
async def get_portfolio(
    include_holding: bool = Query(default=False, description="also return the holding the page opens on"),
    holding: str | None = Query(
        default=None, description="with include_holding: this symbol, else the largest"
    ),
    range: RangeKey = Query(default="1Y", description="with include_holding: price series range"),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Positions with live prices. With `include_holding` the first holding's card comes in the same
    response (one round trip instead of two): the requested symbol when held, else the largest by weight."""
    payload = await valuation_svc.get_portfolio(db, user.id)
    if include_holding and payload["positions"]:
        symbols = [p["symbol"] for p in payload["positions"]]
        largest = sorted(payload["positions"], key=lambda p: (-p["weight_pct"], p["symbol"]))[0]["symbol"]
        symbol: str = holding if holding is not None and holding in symbols else largest
        payload["holding"] = await holding_svc.holding_detail(db, user.id, symbol, range, portfolio=payload)
    return payload


# ── Trade (buy/sell/deposit/withdraw) ────────────────────────────


@router.post("/trade", response_model=TradeExecutionResponse, response_model_exclude_none=True)
@router.post("/trades", response_model=TradeExecutionResponse, response_model_exclude_none=True)
async def execute_trade(
    body: TradeRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Record a trade. Supports buy, sell, deposit (cash), withdraw (cash)."""
    try:
        return await trade_svc.execute_trade(
            db,
            user.id,
            symbol=body.symbol,
            type=body.type,
            quantity=body.quantity,
            price=body.price,
            currency=body.currency,
            trade_date=body.date,
            fees=body.fees,
            deduct_from_cash=body.deduct_from_cash,
            confirm_currency=body.confirm_currency,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except InvalidTickerError as e:
        raise HTTPException(status_code=400, detail=f"Ticker {e.ticker} not found")
    except CurrencyMismatchError as e:
        raise HTTPException(status_code=422, detail=_currency_mismatch_detail(e))
    except FxRateUnavailableError as e:
        raise HTTPException(
            status_code=422,
            detail=f"Exchange rate for {e.from_ccy}→{e.to_ccy} is currently unavailable. Try again shortly.",
        )
    except InsufficientCashError as e:
        if e.needed is not None:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Insufficient cash: {e.available:.2f} {e.currency}, need {e.needed:.2f} {e.currency}. "
                    "Deposit cash first or disable deduct_from_cash."
                ),
            )
        raise HTTPException(status_code=400, detail=f"Insufficient cash: {e.available:.2f}")
    except InsufficientSharesError as e:
        raise HTTPException(status_code=400, detail=f"Insufficient shares: {e.available}")


def _currency_mismatch_detail(e: CurrencyMismatchError) -> dict:
    """Shape a 422 detail body the trade dialog can render directly: the
    message, plus structured fields for a 'use {quote_currency} instead'
    confirm button."""
    suggested_ticker = suggest_ticker_suffix(e.ticker, e.quote_currency)
    message = (
        f"You entered {e.user_currency} for {e.ticker}, but its market quote is denominated "
        f"in {e.quote_currency}."
    )
    if suggested_ticker:
        message += (
            f" If you meant the {e.quote_currency} listing, the ticker is usually '{suggested_ticker}'."
        )
    message += f" Confirm to record this trade in {e.quote_currency} instead, or fix the ticker/currency."
    return {
        "error": "currency_mismatch",
        "message": message,
        "ticker": e.ticker,
        "user_currency": e.user_currency,
        "quote_currency": e.quote_currency,
        "suggested_ticker": suggested_ticker,
    }


# ── Trade history ────────────────────────────────────────────────


@router.get("/trades", response_model=list[TradeHistoryItem])
async def get_trades(
    symbol: str | None = None,
    limit: int = Query(default=50, ge=1, le=1000),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    trades = await trade_log.list_stock_transactions(db, user.id, symbol=symbol, limit=limit)
    base = await get_base_currency(db, user.id)
    fx = await trade_log.get_fx_rates_for_trades(trades, base)
    return [trade_log.trade_view(t, fx) for t in trades]


# ── CRUD (direct edit, no trade log) ────────────────────────────


@router.patch("/{position_id}")
async def update_position(
    position_id: str,
    body: UpdatePosition,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        await position_svc.update_position(db, user.id, position_id, body.model_dump())
    except PositionNotFoundError:
        raise HTTPException(status_code=404, detail="Position not found")
    return {"status": "ok"}


@router.delete("/{position_id}")
async def delete_position(
    position_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        await position_svc.delete_position(db, user.id, position_id)
    except PositionNotFoundError:
        raise HTTPException(status_code=404, detail="Position not found")
    return {"status": "ok"}


# ── Price chart ──────────────────────────────────────────────────


@router.get("/chart/{ticker}")
async def get_price_chart(
    ticker: str,
    range: str = "1y",
    interval: str | None = None,
    user: User = Depends(get_current_user),
):
    valid_ranges = {"1d", "5d", "1mo", "3mo", "6mo", "1y", "2y", "5y", "max"}
    if range not in valid_ranges:
        raise HTTPException(status_code=400, detail="Invalid range")
    # Auto-select interval if not explicitly provided so 1D/1W show intraday detail
    if interval is None:
        if range == "1d":
            interval = "5m"
        elif range == "5d":
            interval = "30m"
        else:
            interval = "1d"
    data = await get_history(ticker, range=range, interval=interval)
    if not data:
        raise HTTPException(status_code=404, detail=f"No data for {ticker}")
    return {"ticker": ticker, "range": range, "data": data}


# ── Portfolio value timeline (built from transactions + yfinance) ──


@router.get("/value-timeline", response_model=list[ValueTimelinePoint])
async def get_value_timeline(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Build day-by-day portfolio value from actual transactions + historical prices."""
    return await timeline_svc.build_value_timeline(db, user.id)


class ClassifyRequest(BaseModel):
    asset_type: str  # equity|etf|index|crypto|bond|commodity|cash


@router.get("/classifications", response_model=list[ClassificationOut])
async def list_classifications(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Every per-symbol classification this user has (or that was auto-detected)."""
    from app.models.portfolio import SymbolClassification

    result = await db.execute(select(SymbolClassification).where(SymbolClassification.user_id == user.id))
    rows = result.scalars().all()
    return [
        {
            "symbol": r.symbol,
            "asset_type": r.asset_type,
            "source": r.source,
            "updated_at": r.updated_at.isoformat(),
        }
        for r in rows
    ]


@router.post("/classifications/{symbol}")
async def set_classification(
    symbol: str,
    body: ClassifyRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """User sets/overrides a symbol's asset_type. Auto-classifier won't overwrite this."""
    from app.services.market import classification as classification_svc

    try:
        row = await classification_svc.set_classification(db, user.id, symbol, body.asset_type, source="user")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return {"symbol": row.symbol, "asset_type": row.asset_type, "source": row.source}


@router.post("/classifications/backfill")
async def backfill_classifications(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Classify every symbol the user has touched that isn't already classified."""
    from app.services.market import classification as classification_svc

    return await classification_svc.backfill_user_classifications(db, user.id)


# ── Live prices (lightweight, polled every few seconds for live ticker) ──


@router.get("/live-prices")
async def get_live_prices(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Lightweight live prices for held positions.

    Prices come from Yahoo Finance (yfinance), cached for a few seconds.
    """
    from app.services.market.prices import get_quotes_batch

    result = await db.execute(
        select(StockPosition).where(
            and_(
                StockPosition.user_id == user.id,
                StockPosition.symbol != "CASH",
                StockPosition.quantity > 0,
            )
        )
    )
    positions = result.scalars().all()
    if not positions:
        return {}

    symbols = {p.symbol for p in positions}

    quotes: dict[str, dict] = {}

    if symbols:
        yf_quotes = await get_quotes_batch(list(symbols), cache_ttl=15)
        for sym, q in yf_quotes.items():
            if sym not in quotes:
                quotes[sym] = {
                    "price": q["price"],
                    "change": q.get("change", 0),
                    "change_pct": q.get("change_pct", 0),
                    "source": "yfinance",
                }

    # Strip source from payload for backwards compat (frontend doesn't need it yet).
    return {
        sym: {"price": q["price"], "change": q.get("change", 0), "change_pct": q.get("change_pct", 0)}
        for sym, q in quotes.items()
    }


# ── Portfolio history ────────────────────────────────────────────


@router.get("/history", response_model=list[PortfolioHistoryPoint])
async def get_portfolio_history(
    days: int = Query(default=90, ge=1, le=3650),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await snapshot_svc.get_portfolio_history(db, user.id, days=days)


# ── Public sharing ──────────────────────────────────────────────


@router.get("/public/status", response_model=PublicShareStatusResponse)
async def get_public_status(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return {"enabled": user.public_portfolio, "token": user.public_share_token}


@router.post("/public/toggle", response_model=PublicShareStatusResponse)
async def toggle_public_portfolio(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    if user.public_portfolio:
        # Turning off: clear the token so old links stop working
        user.public_portfolio = False
        user.public_share_token = None
    else:
        # Turning on: generate a fresh token
        user.public_portfolio = True
        user.public_share_token = secrets.token_urlsafe(32)
    await db.commit()
    return {"enabled": user.public_portfolio, "token": user.public_share_token}
