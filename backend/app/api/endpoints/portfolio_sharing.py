"""Public portfolio sharing endpoints: unauthenticated read-only views."""

from datetime import timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import and_, desc, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import today, user_tz
from app.core.database import get_db
from app.core.money import quantize_to
from app.core.ratelimit import PUBLIC_LIMIT, limiter
from app.models.portfolio import PortfolioSnapshot, StockPosition, StockTransaction
from app.models.user import User
from app.services.market.prices import get_history, get_quotes_batch
from app.services.portfolio import sharing as sharing_svc
from app.services.portfolio.timeline import build_value_timeline
from app.services.portfolio.trade_log import get_fx_rates_for_trades

# ── Public portfolio view (no auth) ────────────────────────────

public_router = APIRouter(prefix="/api/public", tags=["public"])

MAX_TRADES = 500
MAX_HISTORY_DAYS = 3650
VALID_RANGES = {"1d", "5d", "1mo", "3mo", "6mo", "1y", "2y", "5y", "max"}
VALID_INTERVALS = {"1m", "5m", "15m", "30m", "60m", "90m", "1h", "1d", "1wk", "1mo"}


async def _shared_symbols(db: AsyncSession, user_id: str) -> set[str]:
    """Tickers that are part of the shared portfolio: held positions and traded symbols."""
    held = await db.execute(
        select(StockPosition.symbol).where(StockPosition.user_id == user_id, StockPosition.symbol != "CASH")
    )
    traded = await db.execute(
        select(StockTransaction.symbol).where(StockTransaction.user_id == user_id).distinct()
    )
    return {s.upper() for s in held.scalars().all()} | {s.upper() for s in traded.scalars().all()}


async def _lookup_public_user(db: AsyncSession, token: str) -> User:
    result = await db.execute(
        select(User).where(and_(User.public_share_token == token, User.public_portfolio == True))
    )
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="Portfolio not found")
    return user


@public_router.get("/portfolio/{token}")
@limiter.limit(PUBLIC_LIMIT)
async def get_public_portfolio(request: Request, token: str, db: AsyncSession = Depends(get_db)):
    """Mirrors the private dashboard's valuation logic exactly (same
    honesty guarantees: no silent FX=1.0, staleness/warnings surfaced) via
    get_public_portfolio; this router only resolves the
    share token and adds the display name."""
    user = await _lookup_public_user(db, token)
    data = await sharing_svc.get_public_portfolio(db, user.id)
    return {"display_name": user.display_name, **data}


@public_router.get("/portfolio/{token}/chart/{ticker}")
@limiter.limit(PUBLIC_LIMIT)
async def get_public_chart(
    request: Request,
    token: str,
    ticker: str,
    range: str = "1y",
    interval: str | None = None,
    db: AsyncSession = Depends(get_db),
):
    """Public price chart for a ticker of the shared portfolio only (not a general quote proxy)."""
    user = await _lookup_public_user(db, token)
    if range not in VALID_RANGES:
        raise HTTPException(status_code=400, detail="Invalid range")
    if interval is not None and interval not in VALID_INTERVALS:
        raise HTTPException(status_code=400, detail="Invalid interval")
    symbol = ticker.upper()
    if symbol not in await _shared_symbols(db, user.id):
        raise HTTPException(status_code=404, detail="Ticker not found in this portfolio")
    # Auto-select interval if not explicitly provided so 1D/1W show intraday detail
    if interval is None:
        if range == "1d":
            interval = "5m"
        elif range == "5d":
            interval = "30m"
        else:
            interval = "1d"
    data = await get_history(symbol, range=range, interval=interval)
    if not data:
        raise HTTPException(status_code=404, detail=f"No data for {symbol}")
    return {"ticker": symbol, "range": range, "data": data}


@public_router.get("/portfolio/{token}/trades")
@limiter.limit(PUBLIC_LIMIT)
async def get_public_trades(
    request: Request,
    token: str,
    symbol: str | None = Query(default=None, max_length=32),
    limit: int = Query(default=100, ge=1, le=MAX_TRADES),
    db: AsyncSession = Depends(get_db),
):
    """Public trade history. Validates the share token first."""
    user = await _lookup_public_user(db, token)

    query = select(StockTransaction).where(StockTransaction.user_id == user.id)
    if symbol:
        query = query.where(StockTransaction.symbol == symbol.upper())
    query = query.order_by(desc(StockTransaction.executed_at)).limit(limit)
    result = await db.execute(query)
    trades = result.scalars().all()

    fx = await get_fx_rates_for_trades(trades, user.base_currency)
    one = Decimal(1)

    return [
        {
            "id": t.id,
            "symbol": t.symbol,
            "type": t.type,
            "quantity": t.quantity,
            "price": t.price,
            "fees": t.fees,
            "currency": t.currency,
            "date": t.executed_at.isoformat(),
            "total": t.quantity * t.price,
            "total_chf": quantize_to((t.quantity * t.price) * fx.get(t.currency, one), "0.01"),
            "fees_chf": quantize_to(t.fees * fx.get(t.currency, one), "0.01"),
        }
        for t in trades
    ]


@public_router.get("/portfolio/{token}/live-prices")
@limiter.limit(PUBLIC_LIMIT)
async def get_public_live_prices(request: Request, token: str, db: AsyncSession = Depends(get_db)):
    """Public lightweight live prices for held positions."""
    user = await _lookup_public_user(db, token)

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

    tickers = list({p.symbol for p in positions})
    quotes = await get_quotes_batch(tickers, cache_ttl=15)

    return {
        sym: {
            "price": q["price"],
            "change": q.get("change", 0),
            "change_pct": q.get("change_pct", 0),
        }
        for sym, q in quotes.items()
    }


@public_router.get("/portfolio/{token}/value-timeline")
@limiter.limit(PUBLIC_LIMIT)
async def get_public_value_timeline(request: Request, token: str, db: AsyncSession = Depends(get_db)):
    """Public portfolio value timeline built from transactions + yfinance."""
    user = await _lookup_public_user(db, token)
    return await build_value_timeline(db, user.id)


@public_router.get("/portfolio/{token}/history")
@limiter.limit(PUBLIC_LIMIT)
async def get_public_portfolio_history(
    request: Request,
    token: str,
    days: int = Query(default=365, ge=1, le=MAX_HISTORY_DAYS),
    db: AsyncSession = Depends(get_db),
):
    """Public portfolio value history."""
    user = await _lookup_public_user(db, token)

    since = today(user_tz(user)) - timedelta(days=days)
    result = await db.execute(
        select(PortfolioSnapshot)
        .where(and_(PortfolioSnapshot.user_id == user.id, PortfolioSnapshot.snapshot_date >= since))
        .order_by(PortfolioSnapshot.snapshot_date)
    )
    return [
        {"date": s.snapshot_date.isoformat(), "value": s.total_value, "pnl": s.total_pnl}
        for s in result.scalars().all()
    ]
