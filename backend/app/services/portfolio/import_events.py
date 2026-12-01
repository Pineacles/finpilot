"""Broker export import: preview, commit, list and undo.

The file is parsed by `connectors.broker_export`; here each event is planned (`import_plan`),
and a commit writes the new events as rows of the trade log in one transaction, then rebuilds
the touched positions and the account's cash from the log (`ledger`), the same bookkeeping
manual trades, edits and deletes use. Rows carry the batch id, so undo removes exactly them.
"""

import hashlib
from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors.broker_events import CASH_ONLY_KINDS, TRADE_KINDS, EventKind, ParsedExport
from app.connectors.broker_profiles import MAPPED_CODE, PROFILES
from app.core import clock
from app.core.errors import Conflict, Invalid, NotFound
from app.core.money import quantize_to
from app.ingest.batches import raw_token_for
from app.models.account import Account
from app.models.ledger import ImportBatch
from app.models.portfolio import StockTransaction, SymbolClassification
from app.schemas.portfolio_import import (
    ImportCommitResult,
    ImportCounts,
    ImportEventOut,
    ImportPreview,
    UnresolvedInstrument,
)
from app.services import audit
from app.services.actor import Actor
from app.services.market.symbols import SymbolOverride
from app.services.ownership import get_owned
from app.services.portfolio import instrument_types, ledger
from app.services.portfolio.import_fx import RateBook
from app.services.portfolio.import_plan import (
    PlannedEvent,
    build_plan,
    count,
    instrument_currency,
    trade_row,
)
from app.services.user_time import get_base_currency

PREVIEW_EVENT_CAP = 1000


async def broker_account(db: AsyncSession, user_id: str, account_id: str) -> Account:
    """The user's broker account; any other id or kind is refused (a foreign id is a 404)."""
    account = await get_owned(db, Account, user_id, account_id)
    if account.kind != "broker":
        raise Invalid("Imports go into a broker account")
    return account


def _unresolved(items: list[PlannedEvent]) -> list[UnresolvedInstrument]:
    grouped: dict[str, UnresolvedInstrument] = {}
    for p in items:
        if p.status != "unresolved" or p.resolution is None:
            continue
        ev = p.resolution.key
        entry = grouped.get(ev)
        if entry is None:
            entry = UnresolvedInstrument(
                key=ev, symbol=p.event.symbol, isin=p.event.isin, name=p.event.name,
                reason=p.reason or "", events=0,
            )  # fmt: skip
            grouped[ev] = entry
        entry.events += 1
    return list(grouped.values())


def _counts(items: list[PlannedEvent]) -> ImportCounts:
    return ImportCounts(**count(items))


def _event_out(p: PlannedEvent) -> ImportEventOut:
    ev = p.event
    ticker = p.resolution.ticker if p.resolution else None
    return ImportEventOut(
        row=ev.row_no, kind=ev.kind.value, date=ev.executed_at, symbol=ev.symbol,
        ticker=ticker, isin=ev.isin, name=ev.name, quantity=ev.quantity, price=ev.price,
        currency=ev.instrument_currency, amount=ev.amount, status=p.status, reason=p.reason,
    )  # fmt: skip


async def preview(
    db: AsyncSession,
    user_id: str,
    account_id: str,
    parsed: ParsedExport,
    overrides: Mapping[str, SymbolOverride],
) -> ImportPreview:
    """What a commit would add, skip and leave unresolved. Writes nothing."""
    account = await broker_account(db, user_id, account_id)
    items = await build_plan(db, user_id, account, parsed, overrides)
    return ImportPreview(
        profile=parsed.profile,
        account_id=account.id,
        counts=_counts(items),
        unresolved_instruments=_unresolved(items),
        events=[_event_out(p) for p in items[:PREVIEW_EVENT_CAP]],
        events_truncated=len(items) > PREVIEW_EVENT_CAP,
        warnings=parsed.warnings,
    )


async def _fill_cash(
    rows: list[tuple[PlannedEvent, StockTransaction]], account: Account, base: str, book: RateBook
) -> None:
    """Set each row's cash effect in the base currency (the broker's booked amount, converted
    at the rate of its date when the cash currency is not the base)."""
    for p, row in rows:
        ev, day = p.event, p.event.executed_at.date().isoformat()
        cash_ccy = ev.account_currency or account.currency
        if ev.amount is not None:
            amount = book.to_base(ev.amount, cash_ccy, day)
        else:  # buy or sell without a booked amount: price times quantity, in the instrument currency
            ccy, divisor = instrument_currency(ev, account.currency)
            gross = ev.quantity * ev.price / divisor
            amount = book.to_base(-gross if ev.kind == EventKind.BUY else gross, ccy, day)
        amount = quantize_to(amount, "0.01")
        row.cash_amount = amount
        if ev.kind in CASH_ONLY_KINDS:
            row.symbol, row.price, row.currency = "CASH", Decimal(1), base
            row.quantity = abs(amount)
            row.type = "deposit" if amount >= 0 else "withdrawal"


async def _mark_manual(db: AsyncSession, user_id: str, tickers: set[str]) -> None:
    """Instruments the user priced by hand are classified `private`: never fetched, never a warning."""
    if not tickers:
        return
    have = set(
        (
            await db.execute(
                select(SymbolClassification.symbol).where(
                    and_(SymbolClassification.user_id == user_id, SymbolClassification.symbol.in_(tickers))
                )
            )
        )
        .scalars()
        .all()
    )
    for sym in sorted(tickers - have):
        db.add(SymbolClassification(user_id=user_id, symbol=sym, asset_type="private", source="user"))


async def _next_part(db: AsyncSession, user_id: str, sha: str) -> int:
    top = (
        await db.execute(
            select(func.max(ImportBatch.part_index)).where(
                and_(ImportBatch.user_id == user_id, ImportBatch.file_sha256 == sha)
            )
        )
    ).scalar_one()
    return 0 if top is None else int(top) + 1


async def commit(
    db: AsyncSession,
    actor: Actor,
    account_id: str,
    parsed: ParsedExport,
    overrides: Mapping[str, SymbolOverride],
    *,
    filename: str,
    data: bytes,
) -> ImportCommitResult:
    """Write the events that are new, in date order, in one transaction. Safe to repeat: events
    already imported (same broker id, or same content) are skipped."""
    user_id = actor.user_id
    account = await broker_account(db, user_id, account_id)
    items = await build_plan(db, user_id, account, parsed, overrides)
    fresh = [p for p in items if p.status == "add"]
    counts, unresolved, warnings = _counts(items), _unresolved(items), list(parsed.warnings)
    if not fresh:
        return ImportCommitResult(
            batch_id=None, profile=parsed.profile, counts=counts, unresolved_instruments=unresolved, warnings=warnings
        )  # fmt: skip

    base = await get_base_currency(db, user_id)
    book = RateBook(base)
    await book.load({p.event.account_currency or account.currency for p in fresh}
                    | {instrument_currency(p.event, account.currency)[0] for p in fresh if p.event.amount is None})  # fmt: skip
    rows = [(p, trade_row(p.event, p.symbol, user_id, account, parsed.profile)) for p in fresh]
    await _fill_cash(rows, account, base, book)  # FxRateUnavailableError aborts before any write
    if book.approximate:
        warnings.append(
            f"{book.approximate} amount(s) were converted at today's rate: no earlier rate was available"
        )

    sha = hashlib.sha256(data).hexdigest()
    dates = [p.event.executed_at.date() for p in fresh]
    batch = ImportBatch(
        user_id=user_id, account_id=account.id, connector=parsed.profile[:32], filename=filename[:255],
        file_sha256=sha, part_index=await _next_part(db, user_id, sha), size_bytes=len(data), status="committed",
        period_start=min(dates), period_end=max(dates), rows_total=len(items), rows_inserted=len(fresh),
        rows_duplicate=counts.duplicate, rows_failed=counts.unresolved + counts.blocked + counts.unsupported,
        report={"counts": counts.model_dump(), "unresolved": [u.key for u in unresolved]},
        committed_at=clock.utcnow(),
    )  # fmt: skip
    if batch.part_index == 0:  # one encrypted copy per file; the retention job purges it later
        batch.raw_enc = raw_token_for(data)
    try:
        async with db.begin_nested():
            db.add(batch)
            await db.flush()
            for _p, row in rows:
                row.import_batch_id = batch.id
            db.add_all(row for _p, row in rows)
            await db.flush()
    except IntegrityError as exc:
        raise Conflict("Another import changed the same transactions: run the preview again") from exc

    traded = {p.symbol for p, _ in rows if p.event.kind in TRADE_KINDS}
    names = {p.symbol: p.event.name for p, _ in rows if p.event.name and p.symbol in traded}
    isins = {p.symbol: p.event.isin for p, _ in rows if p.event.isin and p.symbol in traded}
    async with db.begin_nested():  # a replay that fails leaves the log untouched
        await ledger.recompute_positions(
            db, user_id, account.id, traded, names=names, isins=isins, source=parsed.profile
        )
        await ledger.recompute_cash(db, user_id, account.id)
    await _mark_manual(
        db, user_id, {p.symbol for p, _ in rows if p.resolution and p.resolution.status == "manual"}
    )
    await instrument_types.apply_instrument_types(
        db,
        user_id,
        instrument_types.symbol_types((p.symbol, p.event.instrument_type) for p, _ in rows),
        manual={p.symbol for p, _ in rows if p.resolution and p.resolution.status == "manual"},
    )
    await audit.record_for_actor(
        db, actor, "portfolio.import.commit", entity_type="import_batch", entity_id=batch.id,
        after={"profile": parsed.profile, "added": len(fresh), "counts": counts.model_dump()},
    )  # fmt: skip
    await db.commit()
    return ImportCommitResult(
        batch_id=batch.id, profile=parsed.profile, counts=counts, unresolved_instruments=unresolved, warnings=warnings
    )  # fmt: skip


async def list_batches(db: AsyncSession, user_id: str, limit: int = 50) -> list[ImportBatch]:
    result = await db.execute(
        select(ImportBatch)
        .join(Account, and_(Account.id == ImportBatch.account_id, Account.user_id == ImportBatch.user_id))
        .where(and_(ImportBatch.user_id == user_id, Account.kind == "broker"))
        .order_by(ImportBatch.created_at.desc())
        .limit(limit)
    )
    return list(result.scalars().all())


async def undo(db: AsyncSession, actor: Actor, batch_id: str) -> int:
    """Remove exactly the batch's rows, rebuild the positions and cash they touched, and delete
    the batch. Refused (Conflict, nothing changed) if later trades depend on the removed buys."""
    batch = await get_owned(db, ImportBatch, actor.user_id, batch_id)
    # Only portfolio batches: a bank statement batch is not undone here.
    is_portfolio = batch.connector in (*PROFILES, MAPPED_CODE)
    account = await db.get(Account, batch.account_id) if batch.account_id else None
    if not is_portfolio or account is None or account.kind != "broker":
        raise NotFound("Import batch not found")
    account_id = account.id
    rows = (
        (await db.execute(select(StockTransaction).where(StockTransaction.import_batch_id == batch.id)))
        .scalars()
        .all()
    )
    symbols = {r.symbol for r in rows if r.type in ("buy", "sell")}
    removed = len(rows)
    try:
        async with db.begin_nested():
            await db.execute(delete(StockTransaction).where(StockTransaction.import_batch_id == batch.id))
            await ledger.recompute_positions(db, actor.user_id, account_id, symbols)
            await ledger.recompute_cash(db, actor.user_id, account_id)
            await db.delete(batch)
    except ledger.NegativePositionError as exc:
        raise Conflict(f"Cannot undo: {exc}") from exc
    after: dict[str, Any] = {"removed": removed, "connector": batch.connector}
    await audit.record_for_actor(
        db, actor, "portfolio.import.undo", entity_type="import_batch", entity_id=batch_id, after=after
    )
    await db.commit()
    return removed
