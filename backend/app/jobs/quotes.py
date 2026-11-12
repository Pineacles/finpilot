"""Quote refresh for every held and watched symbol (plan C.5).

`get_quotes_batch` fetches concurrently through the shared Yahoo client (bounded to 4 requests
in flight) and upserts the successful quotes into `quotes` and the daily close table (`daily_closes`: the day's last quote is its close); a failed fetch never touches the
stored row, so staleness stays honest.
"""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.jobs.registry import Every, Job, JobContext, JobResult, register
from app.models.portfolio import StockPosition, SymbolClassification
from app.models.watchlist import WatchlistItem
from app.services.market import daily_closes
from app.services.market.prices import get_quotes_batch

CASH_SYMBOL = "CASH"


async def symbols_to_refresh(db: AsyncSession) -> list[str]:
    """Held and watched symbols, without cash and without positions their owner marked private."""
    held = (await db.execute(select(StockPosition.user_id, StockPosition.symbol))).all()
    private = {
        (user_id, symbol)
        for user_id, symbol in (
            await db.execute(
                select(SymbolClassification.user_id, SymbolClassification.symbol).where(
                    SymbolClassification.asset_type == "private"
                )
            )
        ).all()
    }
    symbols = {symbol for user_id, symbol in held if (user_id, symbol) not in private}
    symbols |= set((await db.execute(select(WatchlistItem.symbol))).scalars().all())
    symbols.discard(CASH_SYMBOL)
    return sorted(symbols)


async def run(db: AsyncSession, ctx: JobContext) -> JobResult:
    symbols = await symbols_to_refresh(db)
    if not symbols:
        return JobResult(items=0)
    quotes = await get_quotes_batch(symbols, cache_ttl=0, db=db)
    await daily_closes.record_quote_closes(db, quotes)
    await db.commit()
    fresh = sum(1 for q in quotes.values() if not q.get("quote_fetch_failed"))
    missing = len(symbols) - fresh
    return JobResult(items=fresh, note=f"{missing} symbols without a fresh quote" if missing else None)


JOB = register(Job("quotes_refresh", Every(15 * 60), per_user=False, run=run, timeout_s=240))
