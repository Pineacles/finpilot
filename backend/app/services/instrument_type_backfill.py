"""Set the instrument type (etf, stock, ...) of holdings imported before it was stored.

The encrypted original of each Saxo import is kept with its batch (until the retention job purges it),
so it is parsed again with the app's own parser and the type of each symbol is written to the user's
symbol classification. Only `instrument_type` is written on an existing row; `asset_type` is never
touched. Safe to repeat. Callers report counts only.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors.base import ParseError
from app.connectors.broker_events import ParsedExport
from app.connectors.broker_export import parse_export
from app.connectors.broker_profiles import PROFILES
from app.core.crypto import decrypt_bytes
from app.models.account import Account
from app.models.ledger import ImportBatch
from app.services.market.symbols import resolve_symbol
from app.services.portfolio import instrument_types
from app.services.portfolio.symbol_map import load_overrides

CONNECTOR = "saxo_transactions"


@dataclass(slots=True)
class BackfillResult:
    batches: int = 0
    purged: int = 0  # no stored raw file (never kept, or removed by the retention job)
    unreadable: int = 0  # not decryptable or not parseable any more
    symbols: int = 0  # symbols that carry a type
    changed: int = 0  # classification rows created or changed (would be, on a dry run)


async def types_from_file(
    db: AsyncSession, user_id: str, parsed: ParsedExport
) -> tuple[dict[str, str], set[str]]:
    """(ticker -> type word, tickers priced by hand) of a parsed export, resolved as an import does."""
    overrides = await load_overrides(db, user_id)
    pairs: list[tuple[str, str | None]] = []
    manual: set[str] = set()
    for ev in parsed.events:
        if ev.instrument_type and (ev.symbol or ev.isin):
            res = resolve_symbol(ev.symbol, ev.isin, overrides)
            if res.status != "unresolved" and res.ticker:
                pairs.append((res.ticker, ev.instrument_type))
                if res.status == "manual":
                    manual.add(res.ticker)
    return instrument_types.symbol_types(pairs), manual


async def backfill_user(
    db: AsyncSession, user_id: str, *, apply: bool, extra_files: list[tuple[str, bytes]] | None = None
) -> BackfillResult:
    """Read every stored Saxo import of the user (and any `extra_files`, given as (name, bytes))."""
    result = BackfillResult()
    batches = (
        (
            await db.execute(
                select(ImportBatch)
                .where(
                    ImportBatch.user_id == user_id,
                    ImportBatch.connector == CONNECTOR,
                    ImportBatch.status == "committed",
                    ImportBatch.account_id.is_not(None),
                )
                .order_by(ImportBatch.created_at, ImportBatch.id)
            )
        )
        .scalars()
        .all()
    )
    sources: list[tuple[str, bytes, str]] = []  # (filename, data, account currency)
    seen: set[str] = set()
    for batch in batches:
        result.batches += 1
        if batch.raw_enc is None:
            result.purged += 1
            continue
        assert batch.account_id is not None
        plain = decrypt_bytes(batch.raw_enc)
        account = await db.get(Account, batch.account_id)
        if plain is None or account is None:
            result.unreadable += 1
            continue
        if batch.file_sha256 in seen:
            continue  # the parts of one file share one stored copy
        seen.add(batch.file_sha256)
        sources.append((batch.filename, plain, account.currency))
    for name, data in extra_files or []:
        sources.append((name, data, ""))

    types: dict[str, str] = {}
    manual: set[str] = set()
    for name, data, currency in sources:
        try:
            parsed = parse_export(data, name, profile=PROFILES[CONNECTOR], account_currency=currency or None)
        except ParseError:
            result.unreadable += 1
            continue
        found, by_hand = await types_from_file(db, user_id, parsed)
        types.update(found)
        manual |= by_hand
    result.symbols = len(types)
    result.changed = await instrument_types.apply_instrument_types(
        db, user_id, types, manual=manual, apply=apply
    )
    return result
