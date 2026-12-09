"""Response schemas for portfolio positions, trades, and valuation
(app.api.endpoints.portfolio / app.services.portfolio)."""

from decimal import Decimal

from pydantic import BaseModel

from app.core.money import MoneyOut


class PositionOut(BaseModel):
    id: str
    symbol: str
    name: str
    quantity: MoneyOut
    avg_cost_price: MoneyOut
    currency: str
    fx_rate: MoneyOut | None = (
        None  # base currency per unit of the price currency; null for a base-currency price
    )
    fx_rate_date: str | None = None  # YYYY-MM-DD the rate is from (today's, or the last known one)
    fx_rate_last_known: bool = False  # today's rate could not be fetched: this is the last known one
    last_price: MoneyOut | None
    last_price_at: str | None = None
    change: MoneyOut
    change_pct: MoneyOut
    market_value: MoneyOut
    cost_basis: MoneyOut = Decimal(0)  # base currency, what the held units cost on the days of the buys
    unrealized_pnl: MoneyOut  # value now minus cost_basis (base currency)
    # Foreign holdings only: unrealized_pnl = price_effect + currency_effect
    price_effect: MoneyOut | None = None
    currency_effect: MoneyOut | None = None
    pnl_pct: MoneyOut
    weight_pct: MoneyOut
    first_bought: str | None
    trade_count: int
    earnings_date: str | None
    sparkline: list[MoneyOut]
    asset_type: str = "equity"  # equity|etf|index|crypto|bond|commodity|cash, from SymbolClassification
    instrument_type: str | None = None  # the broker's type as a lowercase word: etf, stock, bond, ...
    color_index: int | None = None  # data hue 0 to 5, fixed per holding (also after a sell)
    price_stale: bool = False  # quote fetch failed this request AND last known price is >15min old
    fx_unavailable: bool = (
        False  # no CHF rate known for this currency: market_value/unrealized_pnl are 0.0, not real
    )


class PortfolioResponse(BaseModel):
    total_value: MoneyOut
    total_cost: MoneyOut
    total_pnl: MoneyOut
    total_pnl_pct: MoneyOut
    cash_balance: MoneyOut
    net_deposits: MoneyOut
    # net_deposits plus buys booked without a cash effect: the money put in, the basis of total return
    invested: MoneyOut = Decimal(0)
    base_currency: str
    fx_rates: dict[str, MoneyOut]
    positions_count: int
    positions: list[PositionOut]
    warnings: list[str] = []  # e.g. failed quote/FX fetches this request, never silent


class TradeExecutionResponse(BaseModel):
    """Two shapes depending on trade type: cash deposit/withdraw returns
    `cash_balance`; buy/sell returns symbol/type/quantity/price/currency."""

    status: str
    cash_balance: MoneyOut | None = None
    symbol: str | None = None
    type: str | None = None
    quantity: MoneyOut | None = None
    price: MoneyOut | None = None
    currency: str | None = None


class TradeHistoryItem(BaseModel):
    id: str
    symbol: str
    type: str
    quantity: MoneyOut
    price: MoneyOut
    fees: MoneyOut
    currency: str
    date: str
    total: MoneyOut
    total_chf: MoneyOut
    fees_chf: MoneyOut


class ValueTimelineTrade(BaseModel):
    symbol: str
    type: str
    quantity: MoneyOut
    price: MoneyOut


class ValueTimelinePoint(BaseModel):
    date: str
    value: MoneyOut
    cost: MoneyOut
    pnl: MoneyOut
    trades: list[ValueTimelineTrade] | None = None
    # True when a conversion on this date used the nearest earlier or the current rate.
    fx_fallback: bool = False


class PortfolioHistoryPoint(BaseModel):
    date: str
    value: MoneyOut
    pnl: MoneyOut


class ClassificationOut(BaseModel):
    symbol: str
    asset_type: str
    source: str
    updated_at: str


class PublicShareStatusResponse(BaseModel):
    enabled: bool
    token: str | None
