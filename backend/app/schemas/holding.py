"""Response of the portfolio holding card (`GET /api/dashboard/portfolio/holdings/{symbol}`) and the
trade edit routes."""

import datetime as dt
from typing import Literal

from pydantic import BaseModel, Field

from app.core.money import MoneyOut, PriceIn, QtyIn
from app.schemas.portfolio import PortfolioResponse, TradeHistoryItem

RangeKey = Literal["1D", "1W", "1M", "1Y", "ALL"]


class PricePoint(BaseModel):
    date: str  # YYYY-MM-DD, or YYYY-MM-DD HH:MM (UTC) for 1D and 1W
    close: MoneyOut  # per unit, in the holding's own currency


class PriceSeries(BaseModel):
    range: RangeKey
    interval: str
    source: str  # closes (stored daily closes) | market (the price feed, 1D) | trades (your own trade prices and the last stored quote) | none
    sparse: bool  # fewer points than a chart needs: 1D and 1W often are
    note: str | None = None  # says why the series is sparse or where it comes from
    points: list[PricePoint]


class TradeMarker(BaseModel):
    """A buy, sell or dividend for the chart markers. `amount` is units x price in `currency` for a
    buy or sell and the cash received for a dividend (in the base currency)."""

    id: str
    type: str  # buy | sell | dividend
    date: dt.date
    executed_at: dt.datetime
    units: MoneyOut
    price: MoneyOut
    fees: MoneyOut
    amount: MoneyOut
    currency: str


class HoldingDetail(BaseModel):
    symbol: str
    name: str
    currency: str  # of the price, average cost and series
    base_currency: str  # of value, cost basis, P/L, today's change, weight and dividends
    asset_type: str
    instrument_type: str | None = None  # the broker's type as a lowercase word: etf, stock, bond, ...
    color_index: int | None
    position_id: str | None  # null once the holding is fully sold
    closed: bool
    units: MoneyOut
    last_price: MoneyOut | None
    last_price_at: str | None
    price_stale: bool
    fx_unavailable: bool  # no exchange rate known: the base-currency numbers are not real
    # Foreign holdings: the rate the base-currency numbers use (base currency per unit of `currency`),
    # the day it is from, and whether it is the last known one because today's could not be fetched.
    fx_rate: MoneyOut | None = None
    fx_rate_date: str | None = None
    fx_rate_last_known: bool = False
    value: MoneyOut
    avg_cost: MoneyOut | None  # per unit, in `currency`
    cost_basis: MoneyOut
    pnl: MoneyOut
    price_effect: MoneyOut | None = None  # foreign holdings: the price change at the rate of the purchase
    currency_effect: MoneyOut | None = (
        None  # foreign holdings: the exchange rate moving, pnl = price + currency
    )
    pnl_pct: MoneyOut
    today_change: MoneyOut  # base currency, units x the quote's change today
    today_change_pct: MoneyOut
    weight_pct: MoneyOut
    dividends_total: MoneyOut
    first_bought: str | None
    series: PriceSeries
    trades: list[TradeMarker]  # oldest first
    warnings: list[str] = []


class TradeUpdate(BaseModel):
    """Fields left out stay. A buy or sell may change symbol, type (buy <-> sell), units, price, fees
    and date; a dividend, fee or interest row only its date; its amount is re-entered instead."""

    symbol: str | None = Field(default=None, min_length=1, max_length=32)
    type: Literal["buy", "sell", "deposit", "withdraw", "dividend", "fee", "interest"] | None = None
    quantity: QtyIn | None = Field(default=None, gt=0)
    price: PriceIn | None = Field(default=None, ge=0)
    fees: PriceIn | None = Field(default=None, ge=0)
    date: dt.date | None = None


class TradeUpdateResponse(TradeHistoryItem):
    pass


class PortfolioWithHolding(PortfolioResponse):
    """The positions plus, with `include_holding=true`, the holding the page opens on (one round trip)."""

    holding: HoldingDetail | None = None
