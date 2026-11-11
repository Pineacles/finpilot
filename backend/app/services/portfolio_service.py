"""Business logic for stock portfolio positions, trades, and valuation.

Shared between the JWT-authenticated dashboard router (portfolio.py), the
API-key agent router (agent_portfolio_router.py), and the unauthenticated
public-share router (portfolio_sharing.py) so the three surfaces can't drift
out of sync. Routers stay thin: parse/validate the request, call into this
module, shape the response.
"""

import logging
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from sqlalchemy import and_, desc, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.clock import utcnow
from app.core.money import ZERO, quantize_to, to_decimal
from app.models.account import Account
from app.models.ledger import Transaction
from app.models.portfolio import (
    PortfolioSnapshot,
    Quote,
    StockPosition,
    StockTransaction,
    SymbolClassification,
)
from app.services import classification
from app.services.currency import normalize_currency, normalize_price
from app.services.prices import get_cached_fx_rate, get_fx_rate, get_history, get_quote, get_quotes_batch
from app.services.user_time import get_base_currency, user_today

logger = logging.getLogger(__name__)

# A position is flagged `price_stale` when its live quote fetch failed *this
# request* AND the last successfully-fetched price is older than this.
STALE_PRICE_THRESHOLD = timedelta(minutes=15)


def _as_aware_utc(dt: datetime | None) -> datetime | None:
    """Some DB drivers hand back naive datetimes for a DateTime(timezone=True)
    column even though we always write UTC-aware values. Normalize before
    comparing against an aware "now": otherwise a naive/aware subtraction raises
    TypeError and would take down the whole portfolio response."""
    if dt is None:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)


# Best-effort hint for "you probably meant the listing on this exchange"
# when a trade's user-supplied currency doesn't match the ticker's quote
# currency. Not exhaustive, just a nudge, shown alongside the raw mismatch.
TICKER_SUFFIX_HINTS: dict[str, str] = {
    "GBP": ".L",  # London Stock Exchange
    "EUR": ".DE",  # Frankfurt (common default; actual exchange varies)
    "CHF": ".SW",  # SIX Swiss Exchange  # allow-chf-literal: market data
    "CAD": ".TO",  # Toronto
    "AUD": ".AX",  # ASX
    "HKD": ".HK",  # Hong Kong
    "JPY": ".T",  # Tokyo
    "SEK": ".ST",  # Stockholm
    "NOK": ".OL",  # Oslo
    "DKK": ".CO",  # Copenhagen
    "SGD": ".SI",  # Singapore
    "KRW": ".KS",  # Korea
}


def suggest_ticker_suffix(ticker: str, quote_currency: str) -> str | None:
    """Best-effort 'you probably meant TICKER.XX' suggestion for a currency
    mismatch. Returns None if we don't have a hint or the ticker already
    carries that suffix."""
    suffix = TICKER_SUFFIX_HINTS.get(quote_currency.upper())
    if not suffix or ticker.upper().endswith(suffix):
        return None
    return f"{ticker}{suffix}"


class PositionNotFoundError(Exception):
    def __init__(self, position_id: str):
        self.position_id = position_id
        super().__init__(f"Position not found: {position_id}")


class TradeNotFoundError(Exception):
    def __init__(self, trade_id: str):
        self.trade_id = trade_id
        super().__init__(f"Trade not found: {trade_id}")


class InsufficientCashError(Exception):
    def __init__(self, available: Decimal, needed: Decimal | None = None, currency: str | None = None):
        self.available = available
        self.needed = needed
        self.currency = currency
        super().__init__("Insufficient cash")


class InsufficientSharesError(Exception):
    def __init__(self, available: Decimal):
        self.available = available
        super().__init__("Insufficient shares")


class InvalidTickerError(Exception):
    def __init__(self, ticker: str):
        self.ticker = ticker
        super().__init__(f"Ticker not found: {ticker}")


class CurrencyMismatchError(Exception):
    """Raised by execute_trade when the user-supplied currency doesn't match
    the ticker's live quote currency and the caller hasn't confirmed the
    override. We never silently overwrite the user's input."""

    def __init__(self, ticker: str, user_currency: str, quote_currency: str):
        self.ticker = ticker
        self.user_currency = user_currency
        self.quote_currency = quote_currency
        super().__init__(
            f"Currency mismatch for {ticker}: entered {user_currency}, quote is in {quote_currency}"
        )


class FxRateUnavailableError(Exception):
    def __init__(self, from_ccy: str, to_ccy: str):
        self.from_ccy = from_ccy
        self.to_ccy = to_ccy
        super().__init__(f"Exchange rate unavailable for {from_ccy}->{to_ccy}")


# ── Helpers ──────────────────────────────────────────────────────

# The API says "withdraw"; the stored trade type is "withdrawal".
_STORED_TRADE_TYPE = {"withdraw": "withdrawal"}
_STORED_TRADE_TYPES = {"buy", "sell", "dividend", "fee", "deposit", "withdrawal"}


async def load_quotes(db: AsyncSession, symbols: set[str]) -> dict[str, Quote]:
    """Last stored quote per symbol (market data table `quotes`)."""
    if not symbols:
        return {}
    result = await db.execute(select(Quote).where(Quote.symbol.in_(symbols)))
    return {q.symbol: q for q in result.scalars().all()}


_CHANGE_PCT_LIMIT = Decimal("99999.9999")  # NUMERIC(9, 4)


def _change_pct_for_column(value: object) -> Decimal | None:
    """Percent change quantized to the column scale; NULL when it would overflow
    NUMERIC(9, 4) (a tiny previous close makes the ratio explode)."""
    if value is None:
        return None
    pct = quantize_to(to_decimal(value), "0.0001")
    return pct if abs(pct) <= _CHANGE_PCT_LIMIT else None


async def store_quote(db: AsyncSession, symbol: str, quote: dict) -> None:
    """Upsert a quote into `quotes`.

    The currency code is stored exactly as the exchange quoted it (`GBp` stays
    `GBp`) together with the matching raw price; `last_price_major` converts.
    The quote's own timestamp is kept: a cached fallback quote must not look fresh.
    """
    now = utcnow()
    as_of = quote.get("as_of") or now
    code = quote.get("quoted_currency") or quote.get("currency") or "USD"
    price = quote["quoted_price"] if quote.get("quoted_price") is not None else quote["price"]
    change = quote.get("change")
    values = {
        "symbol": symbol,
        "price": quantize_to(to_decimal(price), "0.000001"),
        "currency": code[:3],
        "change": quantize_to(to_decimal(change), "0.000001") if change is not None else None,
        "change_pct": _change_pct_for_column(quote.get("change_pct")),
        "as_of": as_of,
        "fetched_at": as_of if quote.get("quote_fetch_failed") else now,
    }
    stmt = pg_insert(Quote).values(**values)
    await db.execute(
        stmt.on_conflict_do_update(
            index_elements=[Quote.symbol], set_={k: v for k, v in values.items() if k != "symbol"}
        )
    )


def last_price_major(row: Quote | None) -> Decimal | None:
    """Stored quote price in the major currency unit (pence become pounds)."""
    if row is None:
        return None
    return normalize_price(row.price, row.currency)[0]


def _last_price(symbol: str, quotes: dict[str, Quote]) -> Decimal | None:
    return last_price_major(quotes.get(symbol))


async def get_or_create_brokerage(db: AsyncSession, user_id: str) -> Account:
    result = await db.execute(
        select(Account).where(and_(Account.user_id == user_id, Account.kind == "broker"))
    )
    account = result.scalar_one_or_none()
    if not account:
        account = Account(user_id=user_id, name="Portfolio", kind="broker", currency="USD")
        db.add(account)
        await db.flush()
    return account


async def get_cash_position(db: AsyncSession, user_id: str, account_id: str) -> StockPosition:
    """Get or create the CASH position."""
    result = await db.execute(
        select(StockPosition).where(
            and_(
                StockPosition.user_id == user_id,
                StockPosition.symbol == "CASH",
            )
        )
    )
    cash = result.scalar_one_or_none()
    if not cash:
        cash = StockPosition(
            user_id=user_id,
            account_id=account_id,
            symbol="CASH",
            name="Cash (Uninvested)",
            asset_type="cash",
            quantity=ZERO,
            avg_cost_price=Decimal(1),
            currency=await get_base_currency(db, user_id),
        )
        db.add(cash)
        await db.flush()
    return cash


async def compute_total_wealth(db: AsyncSession, user_id: str) -> Decimal:
    """Real net worth: stock/ETF/crypto position value (at last known price,
    not live-refreshed here) + the CASH position + every bank account's
    transaction-derived balance.

    Shared by the agent's /goals/progress and the dashboard's savings-goal
    endpoints so progress is computed from actual wealth instead of the
    manual, never-updated SavingsGoal.current_amount column.
    """
    pos_result = await db.execute(select(StockPosition).where(StockPosition.user_id == user_id))
    positions = pos_result.scalars().all()
    # Position prices are native-currency: convert to the base currency with the cached FX
    # rate. A never-fetched pair falls back to 1 (same graceful degradation
    # as the trade-history display totals; get_portfolio remains the source
    # of warned, live-priced valuations).
    base = await get_base_currency(db, user_id)
    portfolio_value = ZERO
    stored = await load_quotes(db, {p.symbol for p in positions if p.symbol != "CASH"})
    for p in positions:
        if p.symbol == "CASH":
            continue
        ccy = p.currency or base
        _, divisor = normalize_currency(ccy)
        fx = get_cached_fx_rate(ccy, base) or Decimal(1)
        portfolio_value += (_last_price(p.symbol, stored) or p.avg_cost_price) * p.quantity / divisor * fx
    cash_in_portfolio = sum((p.quantity for p in positions if p.symbol == "CASH"), ZERO)

    acct_result = await db.execute(
        select(Account).where(and_(Account.user_id == user_id, Account.kind == "bank"))
    )
    bank_balance = ZERO
    for acct in acct_result.scalars().all():
        bal_result = await db.execute(
            select(func.coalesce(func.sum(Transaction.amount), 0)).where(
                and_(
                    Transaction.user_id == user_id,
                    Transaction.account_id == acct.id,
                )
            )
        )
        bank_balance += to_decimal(bal_result.scalar())

    return portfolio_value + cash_in_portfolio + bank_balance


# ── Portfolio overview with live prices ──────────────────────────


async def _classification_map(db: AsyncSession, user_id: str, symbols: set[str]) -> dict[str, str]:
    if not symbols:
        return {}
    result = await db.execute(
        select(SymbolClassification).where(
            and_(
                SymbolClassification.user_id == user_id,
                SymbolClassification.symbol.in_(symbols),
            )
        )
    )
    return {r.symbol: r.asset_type for r in result.scalars().all()}


async def _price_stock_positions(
    db: AsyncSession, stock_positions: list[StockPosition], classifications: dict[str, str]
) -> tuple[dict[str, dict], set[str], list[str]]:
    """Refresh live quotes into the `quotes` table (successful fetches only: a
    failed fetch this request never bumps `as_of`, so staleness stays honest).

    Positions classified "private" (no public listing, e.g. pre-IPO shares)
    are permanently unpriceable: they're skipped from the quote batch
    entirely and never contribute to failed_symbols, so they don't trigger
    a "Live price refresh failed" warning on every load. Their market value
    keeps using the stored quote or avg_cost_price as-is.

    Returns (quotes, failed_symbols, warnings).
    """
    quotes: dict[str, dict] = {}
    failed_symbols: set[str] = set()
    warnings: list[str] = []

    priceable = [p for p in stock_positions if classifications.get(p.symbol) != "private"]

    if priceable:
        tickers = list({p.symbol for p in priceable})
        quotes = await get_quotes_batch(tickers)

        for p in priceable:
            q = quotes.get(p.symbol)
            if q and not q.get("quote_fetch_failed"):
                await store_quote(db, p.symbol, q)
            else:
                failed_symbols.add(p.symbol)
        await db.commit()

    if failed_symbols:
        warnings.append(
            f"Live price refresh failed for {', '.join(sorted(failed_symbols))}, "
            f"showing the last known price instead."
        )

    return quotes, failed_symbols, warnings


async def _fx_rates_for_positions(
    stock_positions: list[StockPosition], base: str
) -> tuple[dict[str, Decimal], set[str], list[str]]:
    """Resolve base-currency FX rates for every currency in use. Never silently
    defaults a missing rate to 1.0: falls back to the last known cached
    rate (with a warning), or, if we've never known this rate, excludes
    that currency's positions from CHF totals (with a warning naming them).

    Returns (fx_rates, currencies_excluded_from_totals, warnings).
    """
    fx_rates: dict[str, Decimal] = {}
    excluded_currencies: set[str] = set()
    warnings: list[str] = []

    currencies_needed = {p.currency for p in stock_positions if p.currency != base}
    for ccy in currencies_needed:
        rate = await get_fx_rate(ccy, base)
        if rate is not None:
            fx_rates[ccy] = to_decimal(rate)
            continue

        stale_rate = get_cached_fx_rate(ccy, base)
        if stale_rate is not None:
            fx_rates[ccy] = to_decimal(stale_rate)
            warnings.append(f"Live {ccy}→{base} exchange rate lookup failed, using the last known rate.")
        else:
            excluded_currencies.add(ccy)
            affected = sorted({p.symbol for p in stock_positions if p.currency == ccy})
            warnings.append(
                f"No {ccy}→{base} exchange rate available, "
                f"{', '.join(affected)} excluded from {base} totals until it's back."
            )

    return fx_rates, excluded_currencies, warnings


async def _build_holdings_payload(db: AsyncSession, user_id: str, positions: list[StockPosition]) -> dict:
    """Shared valuation core for the private dashboard and the public share
    view: live prices, base-currency conversion, staleness, asset-type, warnings.
    Does NOT persist a snapshot or compute net_deposits: callers that need
    those (the private view) add them on top.
    """
    cash_pos = next((p for p in positions if p.symbol == "CASH"), None)
    stock_positions = [p for p in positions if p.symbol != "CASH"]
    cash_balance = cash_pos.quantity if cash_pos else ZERO  # Already in the base currency
    base = await get_base_currency(db, user_id)

    if not stock_positions:
        return {
            "total_value": ZERO,
            "total_cost": ZERO,
            "total_pnl": ZERO,
            "total_pnl_pct": ZERO,
            "cash_balance": cash_balance,
            "fx_rates": {},
            "positions": [],
            "warnings": [],
        }

    # Classifications are loaded up front (not after pricing) so
    # _price_stock_positions can skip the quote fetch for "private" positions
    # entirely, instead of fetching and then discarding a failed result.
    classifications = await _classification_map(db, user_id, {p.symbol for p in stock_positions})

    quotes, failed_symbols, price_warnings = await _price_stock_positions(
        db, stock_positions, classifications
    )
    fx_rates, excluded_currencies, fx_warnings = await _fx_rates_for_positions(stock_positions, base)
    warnings = [*price_warnings, *fx_warnings]

    def to_base(amount: Decimal, ccy: str) -> Decimal | None:
        if ccy == base:
            return amount
        if ccy in excluded_currencies:
            return None
        return amount * fx_rates.get(ccy, Decimal(1))

    stored = await load_quotes(db, {p.symbol for p in stock_positions})

    def price_now(p: StockPosition) -> Decimal | None:
        live = quotes.get(p.symbol)
        return to_decimal(live["price"]) if live else _last_price(p.symbol, stored)

    valued = []
    for p in stock_positions:
        mv = to_base((price_now(p) or p.avg_cost_price) * p.quantity, p.currency)
        cost = to_base(p.avg_cost_price * p.quantity, p.currency)
        valued.append((p, mv, cost))

    total_value = sum((mv for _, mv, _ in valued if mv is not None), ZERO)
    total_cost = sum((cost for _, _, cost in valued if cost is not None), ZERO)
    total_pnl = total_value - total_cost
    total_pnl_pct = (total_pnl / total_cost * 100) if total_cost else ZERO

    # Trade history for "bought on" dates
    trade_dates: dict[str, dict] = {}
    trade_result = await db.execute(
        select(
            StockTransaction.symbol,
            func.min(StockTransaction.executed_at).label("first_buy"),
            func.count(StockTransaction.id).label("trade_count"),
        )
        .where(and_(StockTransaction.user_id == user_id, StockTransaction.type == "buy"))
        .group_by(StockTransaction.symbol)
    )
    for r in trade_result.all():
        trade_dates[r.symbol] = {
            "first_buy": r.first_buy.isoformat() if r.first_buy else None,
            "trades": r.trade_count,
        }

    # 7-day sparkline data for each stock
    sparklines: dict[str, list[Decimal]] = {}
    for p in stock_positions:
        hist = await get_history(p.symbol, range="5d", interval="1d")
        if hist:
            sparklines[p.symbol] = [to_decimal(h["close"]) for h in hist]

    now = utcnow()
    pos_list = []
    for p, mv_base, _cost_base in valued:
        q_data = quotes.get(p.symbol, {})
        fx = fx_rates.get(p.currency, Decimal(1))
        td = trade_dates.get(p.symbol, {})
        fx_unavailable = mv_base is None
        mv_base = mv_base or ZERO
        last = price_now(p)
        unrealized = (last - p.avg_cost_price) * p.quantity if last is not None else ZERO
        pnl_base = to_base(unrealized, p.currency) or ZERO
        stored_row = stored.get(p.symbol)
        last_price_at = _as_aware_utc(stored_row.as_of) if stored_row else None
        is_stale = p.symbol in failed_symbols and (
            last_price_at is None or (now - last_price_at) > STALE_PRICE_THRESHOLD
        )
        pos_list.append(
            {
                "id": p.id,
                "symbol": p.symbol,
                "name": q_data.get("name", p.name),
                "quantity": p.quantity,
                "avg_cost_price": p.avg_cost_price,
                "currency": p.currency,
                "fx_rate": fx if p.currency != base else None,
                "last_price": last,
                "last_price_at": last_price_at.isoformat() if last_price_at else None,
                "change": to_decimal(q_data.get("change", 0)),
                "change_pct": to_decimal(q_data.get("change_pct", 0)),
                "market_value": mv_base,
                "unrealized_pnl": pnl_base,
                "pnl_pct": ((last or p.avg_cost_price) / p.avg_cost_price - 1) * 100
                if p.avg_cost_price
                else ZERO,
                "weight_pct": (mv_base / total_value * 100) if total_value else ZERO,
                "first_bought": td.get("first_buy"),
                "trade_count": td.get("trades", 0),
                "earnings_date": None,
                "sparkline": sparklines.get(p.symbol, []),
                "asset_type": classifications.get(p.symbol, "equity"),
                "price_stale": is_stale,
                "fx_unavailable": fx_unavailable,
                "manual_price": classifications.get(p.symbol) == "private",
            }
        )

    return {
        "total_value": total_value,
        "total_cost": total_cost,
        "total_pnl": total_pnl,
        "total_pnl_pct": total_pnl_pct,
        "cash_balance": cash_balance,
        "fx_rates": {k: quantize_to(v, "0.0001") for k, v in fx_rates.items()},
        "positions": sorted(pos_list, key=lambda p: p["market_value"], reverse=True),
        "warnings": warnings,
    }


async def get_portfolio(db: AsyncSession, user_id: str) -> dict:
    """Positions with live prices, CHF-converted totals. Persists refreshed
    quotes into `quotes` and a daily PortfolioSnapshot."""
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
            "net_deposits": ZERO,
            "base_currency": base,
            "fx_rates": {},
            "positions_count": 0,
            "positions": [],
            "warnings": [],
        }

    payload = await _build_holdings_payload(db, user_id, positions)

    # Net deposits (all-time): CASH deposits minus withdrawals. This is the
    # denominator for true all-time P&L: market-value-of-stocks + cash minus
    # the money the user actually put in. Reading from cost-basis would
    # under-report P&L when realised gains have already been booked to cash.
    dep_result = await db.execute(
        select(func.coalesce(func.sum(StockTransaction.quantity), 0)).where(
            and_(
                StockTransaction.user_id == user_id,
                StockTransaction.symbol == "CASH",
                StockTransaction.type == "deposit",
            )
        )
    )
    wd_result = await db.execute(
        select(func.coalesce(func.sum(StockTransaction.quantity), 0)).where(
            and_(
                StockTransaction.user_id == user_id,
                StockTransaction.symbol == "CASH",
                StockTransaction.type == "withdrawal",
            )
        )
    )
    net_deposits = to_decimal(dep_result.scalar()) - to_decimal(wd_result.scalar())

    # Save daily snapshot, dated in the user's timezone
    snap_date = await user_today(db, user_id)
    snap_result = await db.execute(
        select(PortfolioSnapshot).where(
            and_(
                PortfolioSnapshot.user_id == user_id,
                PortfolioSnapshot.account_id.is_(None),
                PortfolioSnapshot.snapshot_date == snap_date,
            )
        )
    )
    snap = snap_result.scalar_one_or_none()
    snap_value = quantize_to(payload["total_value"] + payload["cash_balance"], "0.01")
    snap_cost = quantize_to(payload["total_cost"], "0.01")
    snap_pnl = quantize_to(payload["total_pnl"], "0.01")
    if snap:
        snap.total_value = snap_value
        snap.total_cost = snap_cost
        snap.total_pnl = snap_pnl
    else:
        db.add(
            PortfolioSnapshot(
                user_id=user_id,
                total_value=snap_value,
                total_cost=snap_cost,
                total_pnl=snap_pnl,
                snapshot_date=snap_date,
                currency=base,
                written_by="manual",
            )
        )
    await db.commit()

    return {
        **payload,
        "net_deposits": net_deposits,
        "base_currency": base,
        "positions_count": len(payload["positions"]),
    }


async def get_public_portfolio(db: AsyncSession, user_id: str) -> dict:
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

    payload = await _build_holdings_payload(db, user_id, positions)
    return {
        **payload,
        "base_currency": base,
        "positions_count": len(payload["positions"]),
    }


# ── Trade (buy/sell/deposit/withdraw) ────────────────────────────


async def execute_trade(
    db: AsyncSession,
    user_id: str,
    *,
    symbol: str,
    type: str = "buy",
    quantity: Decimal | int | str,
    price: Decimal | int | str = 0,
    currency: str = "USD",
    trade_date: str | None = None,
    fees: Decimal | int | str = 0,
    deduct_from_cash: bool = True,
    confirm_currency: bool = False,
) -> dict:
    """Record a trade. Supports buy, sell, deposit (cash), withdraw (cash)."""
    account = await get_or_create_brokerage(db, user_id)
    ticker = symbol.upper().strip()
    trade_type = type.lower()
    executed_at = datetime.fromisoformat(trade_date).replace(tzinfo=UTC) if trade_date else utcnow()
    qty = quantize_to(to_decimal(quantity), "0.00000001")
    price = to_decimal(price)
    fees = to_decimal(fees)
    base = await get_base_currency(db, user_id)

    if trade_type not in ("buy", "sell", "deposit", "withdraw"):
        raise ValueError("Type must be buy, sell, deposit, or withdraw")

    # Handle cash deposit/withdraw
    if trade_type in ("deposit", "withdraw"):
        cash = await get_cash_position(db, user_id, account.id)
        if trade_type == "deposit":
            cash.quantity += qty
        else:
            if cash.quantity < qty:
                raise InsufficientCashError(cash.quantity, currency=base)
            cash.quantity -= qty

        db.add(
            StockTransaction(
                user_id=user_id,
                account_id=account.id,
                symbol="CASH",
                type=_STORED_TRADE_TYPE.get(trade_type, trade_type),
                quantity=qty,
                price=Decimal(1),
                fees=ZERO,
                currency=currency,
                executed_at=executed_at,
            )
        )
        await db.commit()
        return {"status": "ok", "cash_balance": cash.quantity}

    # Validate ticker
    if ticker == "CASH":
        raise ValueError("Use deposit/withdraw for cash")

    quote = await get_quote(ticker)
    if not quote:
        raise InvalidTickerError(ticker)

    trade_price = price or to_decimal(quote["price"])

    # Currency check: we never silently overwrite what the user typed.
    # If the quote disagrees, the caller must explicitly confirm the
    # override (confirm_currency=true) before we proceed with the quote's
    # currency; otherwise we reject with enough detail to fix the input.
    # The quote currency is normalized, never upper-cased: "GBp".upper() would erase
    # the subunit and turn pence into pounds.
    yf_ccy = normalize_currency(quote.get("currency") or "")[0]
    # Normalize the RAW user currency string: a subunit code (e.g. GBp
    # pence) also rescales the user-supplied price and fees, so stored
    # trades are always major-currency denominated. Must happen before any
    # .upper() call: "GBp".upper() == "GBP" would erase the subunit and
    # book a 3322.50-pence trade as 3322.50 pounds. Quote prices are
    # already major-unit normalized by get_quote, so only a user-supplied
    # price is rescaled.
    trade_ccy = ""
    if currency:
        trade_ccy, ccy_divisor = normalize_currency(currency)
        if price and ccy_divisor != 1:
            trade_price = trade_price / ccy_divisor
            fees = fees / ccy_divisor
    total_cost = trade_price * qty + fees
    if yf_ccy and trade_ccy and trade_ccy != yf_ccy:
        if not confirm_currency:
            raise CurrencyMismatchError(ticker=ticker, user_currency=trade_ccy, quote_currency=yf_ccy)
        logger.info(
            f"execute_trade: user confirmed currency override for {ticker}: "
            f"'{trade_ccy}' -> quote currency '{yf_ccy}'"
        )
        trade_ccy = yf_ccy
    elif not trade_ccy:
        trade_ccy = yf_ccy or "USD"

    if trade_ccy != base:
        maybe_fx = await get_fx_rate(trade_ccy, base)
        if maybe_fx is None:
            raise FxRateUnavailableError(trade_ccy, base)
        fx = to_decimal(maybe_fx)
    else:
        fx = Decimal(1)
    total_cost_base = quantize_to(total_cost * fx, "0.01")

    # Get or create position
    result = await db.execute(
        select(StockPosition).where(
            and_(
                StockPosition.user_id == user_id,
                StockPosition.symbol == ticker,
            )
        )
    )
    position = result.scalar_one_or_none()
    is_new_position = trade_type == "buy" and position is None

    if trade_type == "buy":
        # Deduct from cash if enabled (cash is in the base currency, convert trade amount)
        if deduct_from_cash:
            cash = await get_cash_position(db, user_id, account.id)
            if cash.quantity < total_cost_base:
                raise InsufficientCashError(cash.quantity, total_cost_base, base)
            cash.quantity = quantize_to(cash.quantity - total_cost_base, "0.00000001")

        if position:
            # Update avg cost: weighted average
            old_total = position.avg_cost_price * position.quantity
            new_total = trade_price * qty
            new_qty = position.quantity + qty
            position.avg_cost_price = (
                quantize_to((old_total + new_total) / new_qty, "0.000001") if new_qty else ZERO
            )
            position.quantity = new_qty
        else:
            position = StockPosition(
                user_id=user_id,
                account_id=account.id,
                symbol=ticker,
                name=quote.get("name", ticker),
                quantity=qty,
                avg_cost_price=quantize_to(trade_price, "0.000001"),
                currency=trade_ccy,
            )
            db.add(position)
            await store_quote(db, ticker, quote)

    elif trade_type == "sell":
        if not position or position.quantity < qty:
            raise InsufficientSharesError(position.quantity if position else ZERO)

        # Add proceeds to cash in the base currency (convert from trade currency)
        if deduct_from_cash:
            proceeds_base = quantize_to(((trade_price * qty) - fees) * fx, "0.01")
            cash = await get_cash_position(db, user_id, account.id)
            cash.quantity = quantize_to(cash.quantity + proceeds_base, "0.00000001")

        position.quantity -= qty
        if position.quantity <= 0:
            await db.delete(position)

    # Log trade (use corrected trade_ccy, not raw user-supplied currency)
    db.add(
        StockTransaction(
            user_id=user_id,
            account_id=account.id,
            symbol=ticker,
            type=trade_type,
            quantity=qty,
            price=quantize_to(trade_price, "0.000001"),
            fees=quantize_to(fees, "0.01"),
            currency=trade_ccy,
            executed_at=executed_at,
        )
    )

    await db.commit()

    if is_new_position:
        # Best-effort: a new position created through a trade should get an
        # asset-type classification, but a classification failure (e.g. the
        # yfinance lookup being down) must never fail the trade itself.
        try:
            await classification.ensure_classified(db, user_id, ticker)
        except Exception as e:
            logger.warning(f"ensure_classified failed for new position {ticker}: {e}")

    return {
        "status": "ok",
        "symbol": ticker,
        "type": trade_type,
        "quantity": qty,
        "price": quantize_to(trade_price, "0.000001"),
        "currency": trade_ccy,
    }


# ── Trade history / CRUD ─────────────────────────────────────────


async def list_stock_transactions(
    db: AsyncSession, user_id: str, *, symbol: str | None = None, limit: int = 50
) -> list[StockTransaction]:
    query = select(StockTransaction).where(StockTransaction.user_id == user_id)
    if symbol:
        query = query.where(StockTransaction.symbol == symbol.upper())
    query = query.order_by(desc(StockTransaction.executed_at)).limit(limit)
    result = await db.execute(query)
    return list(result.scalars().all())


async def get_fx_rates_for_trades(trades: list[StockTransaction], base: str) -> dict[str, Decimal]:
    """Prefetch FX rates (to `base`) for every distinct trade currency.

    Falls back to a stale cached rate if the live lookup fails; a currency
    genuinely missing from the dict (never known) is left out, and callers
    fall back to displaying 1x for that historical row rather than crashing.
    This is a secondary, backwards-looking display total, not the primary
    base-currency totals guarded by get_portfolio()'s warnings contract.
    """
    currencies = {t.currency for t in trades if t.currency != base}
    fx: dict[str, Decimal] = {}
    for ccy in currencies:
        rate = await get_fx_rate(ccy, base)
        if rate is None:
            rate = get_cached_fx_rate(ccy, base)
        if rate is not None:
            fx[ccy] = to_decimal(rate)
    return fx


async def update_trade(db: AsyncSession, user_id: str, trade_id: str, updates: dict) -> StockTransaction:
    """Update a stock transaction. `updates` keys: symbol, type, quantity,
    price, fees, currency, date. Only non-None values are applied."""
    result = await db.execute(
        select(StockTransaction).where(
            and_(StockTransaction.id == trade_id, StockTransaction.user_id == user_id)
        )
    )
    txn = result.scalar_one_or_none()
    if not txn:
        raise TradeNotFoundError(trade_id)

    if updates.get("symbol") is not None:
        txn.symbol = updates["symbol"].upper().strip()
    if updates.get("type") is not None:
        stored_type = _STORED_TRADE_TYPE.get(updates["type"], updates["type"])
        if stored_type not in _STORED_TRADE_TYPES:
            raise ValueError(f"Invalid trade type: {updates['type']}")
        txn.type = stored_type
    if updates.get("quantity") is not None:
        txn.quantity = quantize_to(to_decimal(updates["quantity"]), "0.00000001")
    if updates.get("price") is not None:
        txn.price = quantize_to(to_decimal(updates["price"]), "0.000001")
    if updates.get("fees") is not None:
        txn.fees = quantize_to(to_decimal(updates["fees"]), "0.01")
    if updates.get("currency") is not None:
        txn.currency = updates["currency"]
    if updates.get("date") is not None:
        txn.executed_at = datetime.fromisoformat(updates["date"]).replace(tzinfo=UTC)

    await db.commit()
    return txn


async def delete_trade(db: AsyncSession, user_id: str, trade_id: str) -> None:
    result = await db.execute(
        select(StockTransaction).where(
            and_(StockTransaction.id == trade_id, StockTransaction.user_id == user_id)
        )
    )
    txn = result.scalar_one_or_none()
    if not txn:
        raise TradeNotFoundError(trade_id)
    await db.delete(txn)
    await db.commit()


# ── Position CRUD (direct edit, no trade log) ────────────────────


async def update_position(db: AsyncSession, user_id: str, position_id: str, updates: dict) -> None:
    result = await db.execute(
        select(StockPosition).where(
            and_(
                StockPosition.id == position_id,
                StockPosition.user_id == user_id,
            )
        )
    )
    pos = result.scalar_one_or_none()
    if not pos:
        raise PositionNotFoundError(position_id)
    if updates.get("quantity") is not None:
        pos.quantity = quantize_to(to_decimal(updates["quantity"]), "0.00000001")
    if updates.get("avg_cost_price") is not None:
        pos.avg_cost_price = quantize_to(to_decimal(updates["avg_cost_price"]), "0.000001")
    await db.commit()


async def delete_position(db: AsyncSession, user_id: str, position_id: str) -> None:
    result = await db.execute(
        select(StockPosition).where(
            and_(
                StockPosition.id == position_id,
                StockPosition.user_id == user_id,
            )
        )
    )
    pos = result.scalar_one_or_none()
    if not pos:
        raise PositionNotFoundError(position_id)
    await db.delete(pos)
    await db.commit()


# ── Portfolio value timeline (built from transactions + yfinance) ──


async def build_value_timeline(db: AsyncSession, user_id: str) -> list[dict]:
    """Build day-by-day portfolio value from actual transactions + historical
    prices. Shared by the private dashboard timeline and the public share
    timeline."""
    # Get all trades ordered by date
    result = await db.execute(
        select(StockTransaction)
        .where(StockTransaction.user_id == user_id)
        .order_by(StockTransaction.executed_at)
    )
    all_trades = result.scalars().all()

    if not all_trades:
        return []

    # Collect unique stock symbols (exclude CASH)
    symbols = list({t.symbol for t in all_trades if t.symbol != "CASH"})

    # Fetch historical prices for each symbol from first trade date
    first_date = all_trades[0].executed_at.date()
    base = await get_base_currency(db, user_id)
    days_needed = ((await user_today(db, user_id)) - first_date).days + 1
    if days_needed < 30:
        yf_range = "1mo"
    elif days_needed < 90:
        yf_range = "3mo"
    elif days_needed < 180:
        yf_range = "6mo"
    elif days_needed < 365:
        yf_range = "1y"
    elif days_needed < 730:
        yf_range = "2y"
    else:
        yf_range = "5y"

    # symbol -> {date_str -> close_price}
    price_history: dict[str, dict[str, Decimal]] = {}
    # symbol -> currency (for FX conversion)
    symbol_currency: dict[str, str] = {}
    for sym in symbols:
        hist = await get_history(sym, range=yf_range, interval="1d")
        if hist:
            price_history[sym] = {h["date"]: to_decimal(h["close"]) for h in hist}

    # Collect unique trade currencies and prefetch FX rates to the base currency.
    # Currencies are normalized to their major unit first: a GBp (pence)
    # trade must be divided by 100 and converted at the GBP rate, otherwise
    # a 3322.50-GBp Shell buy books as 3322.50 POUNDS and craters the
    # timeline's cash balance by 100x the real amount.
    # (Cash position is base-currency denominated; stock trades may be in any currency)
    trade_currencies: set[str] = {normalize_currency(t.currency)[0] for t in all_trades if t.symbol != "CASH"}
    for t in all_trades:
        if t.symbol != "CASH":
            symbol_currency[t.symbol] = t.currency
    fx_rates: dict[str, Decimal] = {}
    for ccy in trade_currencies:
        rate = await get_fx_rate(ccy, base)
        if rate is None:
            rate = get_cached_fx_rate(ccy, base)
        if rate is not None:
            fx_rates[ccy] = to_decimal(rate)

    def _to_base(amount: Decimal, ccy: str) -> Decimal:
        # This is a historical timeline reconstruction, not the live totals
        # guarded by get_portfolio()'s warnings contract; a 1x fallback here
        # only bites if we've *never* known this currency's rate at all.
        major, divisor = normalize_currency(ccy)
        return amount / divisor * fx_rates.get(major, Decimal(1))

    # Collect all unique dates from price history
    all_dates: set[str] = set()
    for prices in price_history.values():
        all_dates.update(prices.keys())
    # Also add trade dates
    for t in all_trades:
        all_dates.add(t.executed_at.date().isoformat())

    if not all_dates:
        return []

    # Price history can reach further back than the account: dates before
    # the first trade would just chart a meaningless flat zero tail.
    first_date_iso = first_date.isoformat()
    sorted_dates = sorted(d for d in all_dates if d >= first_date_iso)

    # Walk through dates, building cumulative positions (all values in the base currency)
    holdings: dict[str, Decimal] = {}  # symbol -> quantity
    cash = ZERO  # base-currency cash balance
    net_deposits = ZERO  # cumulative deposits minus withdrawals (base currency)
    trade_idx = 0
    # Most recent trade price per symbol: the valuation fallback for symbols
    # with no fetchable price history (in the symbol's trade currency).
    last_trade_price: dict[str, Decimal] = {}

    timeline = []
    for d in sorted_dates:
        # Apply all trades on or before this date
        while trade_idx < len(all_trades):
            t = all_trades[trade_idx]
            td = t.executed_at.date().isoformat()
            if td > d:
                break

            if t.symbol == "CASH":
                # CASH deposits/withdrawals are already base-currency denominated
                if t.type == "deposit":
                    cash += t.quantity
                    net_deposits += t.quantity
                elif t.type == "withdrawal":
                    cash -= t.quantity
                    net_deposits -= t.quantity
            elif t.type == "buy":
                cost_base = _to_base(t.quantity * t.price + t.fees, t.currency)
                holdings[t.symbol] = holdings.get(t.symbol, ZERO) + t.quantity
                cash -= cost_base
                last_trade_price[t.symbol] = t.price
            elif t.type == "sell":
                proceeds_base = _to_base(t.quantity * t.price - t.fees, t.currency)
                holdings[t.symbol] = max(ZERO, holdings.get(t.symbol, ZERO) - t.quantity)
                cash += proceeds_base
                last_trade_price[t.symbol] = t.price

            trade_idx += 1

        # Calculate portfolio value on this date (all in the base currency)
        total_value = cash
        for sym, qty in holdings.items():
            if qty <= 0:
                continue
            # Find price on this date (or most recent before)
            prices = price_history.get(sym, {})
            price = prices.get(d)
            if price is None:
                # Find the most recent price before this date
                prev_dates = [pd for pd in sorted(prices.keys()) if pd <= d]
                # No history at all (unlisted symbol, failed fetch): fall
                # back to the most recent trade price instead of valuing the
                # holding at 0, which used to crater the chart.
                price = prices[prev_dates[-1]] if prev_dates else last_trade_price.get(sym, ZERO)
            # Historical price is in stock's native currency; convert using the current FX rate
            # (Using current FX rate as a simplification; historical FX rates are out of scope)
            sym_ccy = symbol_currency.get(sym, "USD")
            total_value += _to_base(qty * price, sym_ccy)

        # Find trades on this date for markers
        day_trades = [
            {"symbol": t.symbol, "type": t.type, "quantity": t.quantity, "price": t.price}
            for t in all_trades
            if t.executed_at.date().isoformat() == d
        ]

        timeline.append(
            {
                "date": d,
                "value": quantize_to(total_value, "0.01"),
                "cost": quantize_to(net_deposits, "0.01"),
                "pnl": quantize_to(total_value - net_deposits, "0.01"),
                "trades": day_trades if day_trades else None,
            }
        )

    return timeline


# ── Portfolio history (persisted snapshots) ──────────────────────


async def get_portfolio_history(db: AsyncSession, user_id: str, days: int = 90) -> list[dict]:
    since = (await user_today(db, user_id)) - timedelta(days=days)
    result = await db.execute(
        select(PortfolioSnapshot)
        .where(and_(PortfolioSnapshot.user_id == user_id, PortfolioSnapshot.snapshot_date >= since))
        .order_by(PortfolioSnapshot.snapshot_date)
    )
    return [
        {"date": s.snapshot_date.isoformat(), "value": s.total_value, "pnl": s.total_pnl}
        for s in result.scalars().all()
    ]
