"""Response schemas for the watchlist (app.api.endpoints.watchlist /
app.services.watchlist_service). Tracking only: no analysis, no
recommendations."""

from pydantic import BaseModel

from app.core.money import MoneyOut


class WatchlistItemOut(BaseModel):
    id: str
    symbol: str
    added_at: str | None
    price: MoneyOut | None
    change: MoneyOut | None
    change_pct: MoneyOut | None
    currency: str | None
    name: str | None
    quote_unavailable: bool = False
