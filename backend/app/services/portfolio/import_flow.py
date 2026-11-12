"""Broker export import for the dashboard and the agent API: parse an uploaded file with a profile
or a column mapping, preview, commit as one undoable batch, list and undo batches, symbol overrides.

The routers read the upload (size-bounded) and pass the bytes; everything else happens here.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors.base import ParseError
from app.connectors.broker_events import ParsedExport
from app.connectors.broker_export import parse_export
from app.connectors.broker_profiles import MAPPED_CODE, PROFILES, BrokerMapping
from app.core.errors import Invalid
from app.schemas.portfolio_import import (
    ImportBatchOut,
    ImportCommitResult,
    ImportPreview,
    ProfileOut,
    SymbolOverrideOut,
)
from app.services.actor import Actor
from app.services.market.symbols import SymbolOverride
from app.services.portfolio import import_events, symbol_map

MAX_IMPORT_BYTES = 10 * 1024 * 1024
DEFAULT_PROFILE = "saxo_transactions"


def _json(raw: str | None, what: str) -> Any:
    if not raw or not raw.strip():
        return None
    try:
        return json.loads(raw)
    except ValueError as exc:
        raise Invalid(f"{what} must be valid JSON") from exc


async def check_account(db: AsyncSession, user_id: str, account_id: str) -> None:
    """The account must be a broker account of the caller (404 or 400 otherwise), before any file is read."""
    await import_events.broker_account(db, user_id, account_id)


async def _parsed(
    db: AsyncSession, user_id: str, data: bytes, name: str, account_id: str, profile: str, mapping: str | None
) -> ParsedExport:
    account = await import_events.broker_account(db, user_id, account_id)  # ownership before any parsing
    spec = _json(mapping, "mapping")
    try:
        if profile == MAPPED_CODE or spec is not None:
            if spec is None:
                raise Invalid("The mapped profile needs a mapping")
            return await asyncio.to_thread(
                parse_export,
                data,
                name,
                mapping=BrokerMapping.model_validate(spec),
                account_currency=account.currency,
            )
        if profile in PROFILES:
            return await asyncio.to_thread(
                parse_export, data, name, profile=PROFILES[profile], account_currency=account.currency
            )
        raise Invalid(f"Unknown profile: {profile[:40]}")
    except ParseError as exc:
        raise Invalid(str(exc)) from exc
    except ValueError as exc:  # an invalid mapping
        raise Invalid(f"Invalid mapping: {exc}") from exc


async def _overrides(db: AsyncSession, user_id: str, raw: str | None) -> dict[str, SymbolOverride]:
    try:
        sent = symbol_map.parse_overrides(raw)
    except ValueError as exc:
        raise Invalid(str(exc)) from exc
    return {**await symbol_map.load_overrides(db, user_id), **sent}


async def preview(
    db: AsyncSession,
    user_id: str,
    *,
    data: bytes,
    name: str,
    account_id: str,
    profile: str,
    mapping: str | None,
    overrides: str | None,
) -> ImportPreview:
    """What the file would add, skip and leave unresolved. Writes nothing."""
    parsed = await _parsed(db, user_id, data, name, account_id, profile, mapping)
    return await import_events.preview(
        db, user_id, account_id, parsed, await _overrides(db, user_id, overrides)
    )


async def commit(
    db: AsyncSession,
    actor: Actor,
    *,
    data: bytes,
    name: str,
    account_id: str,
    profile: str,
    mapping: str | None,
    overrides: str | None,
    save_overrides: bool,
) -> ImportCommitResult:
    """Import the new events as one undoable batch. Repeating the same file adds nothing."""
    parsed = await _parsed(db, actor.user_id, data, name, account_id, profile, mapping)
    merged = await _overrides(db, actor.user_id, overrides)
    if save_overrides:
        await symbol_map.save_overrides(db, actor.user_id, merged, replace=True)
    return await import_events.commit(db, actor, account_id, parsed, merged, filename=name, data=data)


def profiles() -> list[ProfileOut]:
    out = [
        ProfileOut(code=p.code, label=p.label, fields={k: list(v) for k, v in p.aliases.items()})
        for p in PROFILES.values()
    ]
    out.append(
        ProfileOut(code=MAPPED_CODE, label="Mapped export: you choose the columns", fields={}, mapped=True)
    )
    return out


async def batches(db: AsyncSession, user_id: str) -> list[ImportBatchOut]:
    rows = await import_events.list_batches(db, user_id)
    return [ImportBatchOut.model_validate(r, from_attributes=True) for r in rows]


async def undo(db: AsyncSession, actor: Actor, batch_id: str) -> int:
    return await import_events.undo(db, actor, batch_id)


async def put_overrides(
    db: AsyncSession, user_id: str, body: dict[str, Any], replace: bool
) -> dict[str, SymbolOverrideOut]:
    try:
        parsed = symbol_map.parse_overrides(body)
        saved = await symbol_map.save_overrides(db, user_id, parsed, replace=replace)
    except ValueError as exc:
        raise Invalid(str(exc)) from exc
    await db.commit()
    return {k: SymbolOverrideOut(ticker=v.ticker, manual=v.manual) for k, v in saved.items()}


async def get_overrides(db: AsyncSession, user_id: str) -> dict[str, SymbolOverrideOut]:
    loaded = await symbol_map.load_overrides(db, user_id)
    return {k: SymbolOverrideOut(ticker=v.ticker, manual=v.manual) for k, v in loaded.items()}
