"""What an import would do: every event gets one status, nothing is written here."""

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors.broker_events import (
    APPLIED_KINDS,
    CASH_ONLY_KINDS,
    TRADE_KINDS,
    EventKind,
    ParsedExport,
    PortfolioEvent,
)
from app.core.money import ZERO, normalize_iso_currency, quantize_to
from app.models.account import Account
from app.models.portfolio import StockPosition, StockTransaction
from app.models.types import new_id
from app.schemas.portfolio_import import EventStatus
from app.services.market.currency import normalize_currency
from app.services.market.symbols import Resolution, SymbolOverride, resolve_symbol
from app.services.portfolio import ledger

_CHUNK = 1000
BLOCKED_REASON = "sells more shares than were held on that date: import the earlier history first"
DRIFT_REASON = (
    "the existing position was changed without a trade (edited directly): fix or delete it, then import"
)


@dataclass
class PlannedEvent:
    event: PortfolioEvent
    status: EventStatus
    resolution: Resolution | None = None
    symbol: str = "CASH"  # the position symbol the row is booked under
    reason: str | None = None

    @property
    def counts_as_trade(self) -> bool:
        return self.event.kind in TRADE_KINDS


def instrument_currency(ev: PortfolioEvent, account_ccy: str) -> tuple[str, Decimal]:
    """(major currency, divisor) the event's price is quoted in; the account's when unstated."""
    return normalize_currency(ev.instrument_currency or account_ccy)


def trade_fees(ev: PortfolioEvent, price_major: Decimal, account_ccy: str) -> Decimal:
    """Fees in the trade (instrument) currency. The file gives them in the account currency, so
    when the two differ they are converted with the rate implied by the booked amount; 0 when
    that is unknowable (the cash amount still includes them)."""
    if not ev.fees:
        return ZERO
    cash_ccy = normalize_currency(ev.account_currency or account_ccy)[0]
    if instrument_currency(ev, account_ccy)[0] == cash_ccy:
        return quantize_to(ev.fees, "0.01")
    gross_instr = ev.quantity * price_major
    if ev.amount is None or not gross_instr:
        return ZERO
    gross_acct = abs(ev.amount) - ev.fees if ev.kind == EventKind.BUY else abs(ev.amount) + ev.fees
    if gross_acct <= 0:
        return ZERO
    return quantize_to(ev.fees * gross_instr / gross_acct, "0.01")


def trade_row(
    ev: PortfolioEvent, symbol: str, user_id: str, account: Account, source: str
) -> StockTransaction:
    """The log row for an event (transient: no cash amount, no batch yet)."""
    ccy, divisor = instrument_currency(ev, account.currency)
    price = ev.price / divisor
    is_trade = ev.kind in TRADE_KINDS
    return StockTransaction(
        id=new_id(),
        user_id=user_id,
        account_id=account.id,
        symbol=symbol,
        type=ev.kind.value,
        quantity=ev.quantity if is_trade else ZERO,
        price=quantize_to(price, "0.000001") if is_trade else ZERO,
        fees=trade_fees(ev, price, account.currency) if is_trade else ZERO,
        currency=ccy,
        executed_at=ev.executed_at,
        source=source,
        external_ref=ev.external_ref,
    )


async def _existing_refs(
    db: AsyncSession, user_id: str, account_id: str, source: str, refs: list[str]
) -> set[str]:
    found: set[str] = set()
    for i in range(0, len(refs), _CHUNK):
        rows = await db.execute(
            select(StockTransaction.external_ref).where(
                and_(
                    StockTransaction.user_id == user_id,
                    StockTransaction.account_id == account_id,
                    StockTransaction.source == source,
                    StockTransaction.external_ref.in_(refs[i : i + _CHUNK]),
                )
            )
        )
        found.update(r for r in rows.scalars().all() if r)
    return found


def _unknown_currency(ev: PortfolioEvent) -> bool:
    for code in (ev.instrument_currency, ev.account_currency):
        try:
            if code:
                normalize_iso_currency(normalize_currency(code)[0])
        except ValueError:
            return True
    return False


def _classify(ev: PortfolioEvent, overrides: Mapping[str, SymbolOverride]) -> PlannedEvent:
    if ev.kind in (EventKind.CORPORATE_ACTION, EventKind.UNSUPPORTED):
        return PlannedEvent(
            ev, "unsupported", reason="corporate actions and unknown row types are not applied"
        )
    if ev.kind == EventKind.FX_CONVERSION:
        return PlannedEvent(
            ev, "no_effect", reason="a currency conversion has no effect on one-currency cash"
        )
    if _unknown_currency(ev):
        return PlannedEvent(ev, "unsupported", reason="unknown currency code")
    if ev.kind in CASH_ONLY_KINDS or not (ev.symbol or ev.isin):
        return PlannedEvent(ev, "add")
    res = resolve_symbol(ev.symbol, ev.isin, overrides)
    if res.status == "unresolved":
        if ev.kind in TRADE_KINDS:
            return PlannedEvent(ev, "unresolved", res, reason=res.reason)
        return PlannedEvent(ev, "add", res)  # income and fees need no position: booked to cash
    return PlannedEvent(ev, "add", res, symbol=res.ticker or "CASH")


async def _drifted_symbols(
    db: AsyncSession, user_id: str, account_id: str, logs: Mapping[str, list[StockTransaction]]
) -> set[str]:
    """Symbols whose stored position is not what the trade log replays to (a direct edit): a
    rebuild would silently overwrite that number, so the import refuses to touch them."""
    positions = (
        await db.execute(
            select(StockPosition).where(
                and_(
                    StockPosition.user_id == user_id,
                    StockPosition.account_id == account_id,
                    StockPosition.symbol.in_(list(logs)),
                )
            )
        )
    ).scalars()
    held = {p.symbol: p.quantity for p in positions}
    drifted: set[str] = set()
    for sym, trades in logs.items():
        try:
            holding = ledger.replay(sym, trades)
        except ledger.NegativePositionError:
            drifted.add(sym)
            continue
        if (holding.quantity if holding else ZERO) != held.get(sym, ZERO):
            drifted.add(sym)
    return drifted


async def _mark_blocked(
    db: AsyncSession, user_id: str, account: Account, source: str, items: list[PlannedEvent]
) -> None:
    trades = [p for p in items if p.status == "add" and p.counts_as_trade]
    symbols = sorted({p.symbol for p in trades})
    if not symbols:
        return
    existing = await ledger.load_trades(db, user_id, account.id, symbols)
    drifted = await _drifted_symbols(db, user_id, account.id, existing)
    rows = {p.event.external_ref: trade_row(p.event, p.symbol, user_id, account, source) for p in trades}
    for sym in symbols:
        mine = [r for r in rows.values() if r.symbol == sym]
        rejected = {r.id for r in ledger.unsellable(sym, [*existing[sym], *mine])}
        for p in trades:
            if p.symbol == sym and sym in drifted:
                p.status, p.reason = "blocked", DRIFT_REASON
            elif p.symbol == sym and rows[p.event.external_ref].id in rejected:
                p.status, p.reason = "blocked", BLOCKED_REASON


async def build_plan(
    db: AsyncSession,
    user_id: str,
    account: Account,
    parsed: ParsedExport,
    overrides: Mapping[str, SymbolOverride],
) -> list[PlannedEvent]:
    """Classify every event: add, duplicate, unresolved, blocked, unsupported or no_effect."""
    items = [_classify(ev, overrides) for ev in parsed.events]
    refs = [p.event.external_ref for p in items if p.event.kind in APPLIED_KINDS]
    have = await _existing_refs(db, user_id, account.id, parsed.profile, refs)
    for p in items:
        if p.status == "add" and p.event.external_ref in have:
            p.status, p.reason = "duplicate", "already imported"
    await _mark_blocked(db, user_id, account, parsed.profile, items)
    return items


def count(items: list[PlannedEvent]) -> Counter[str]:
    return Counter(p.status for p in items)
