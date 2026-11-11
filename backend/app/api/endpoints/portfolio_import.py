"""Broker export import: preview, commit, undo and the symbol overrides.

Two surfaces over the same handlers: the dashboard (session cookie) and the agent API
(`read` key for previews and reads, `write` key for commit, undo and saving overrides).
"""

import json
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.concurrency import run_in_threadpool
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import get_current_user, require_key
from app.connectors.base import ParseError
from app.connectors.broker_events import ParsedExport
from app.connectors.broker_export import parse_export
from app.connectors.broker_profiles import MAPPED_CODE, PROFILES, BrokerMapping
from app.core.database import get_db
from app.core.errors import Invalid
from app.core.uploads import read_upload
from app.models.enums import ActorKind, AgentScope
from app.models.user import User
from app.schemas.portfolio_import import (
    ImportBatchOut,
    ImportCommitResult,
    ImportPreview,
    ImportUndoResult,
    ProfileOut,
    SymbolOverrideOut,
)
from app.services.actor import Actor
from app.services.auth import agent_keys
from app.services.market.symbols import SymbolOverride
from app.services.portfolio import import_events, symbol_map

MAX_IMPORT_BYTES = 10 * 1024 * 1024
DEFAULT_PROFILE = "saxo_transactions"

router = APIRouter(prefix="/api/dashboard/portfolio/imports", tags=["portfolio-import"])
agent_router = APIRouter(prefix="/portfolio/imports", tags=["agent"])


def _json(raw: str | None, what: str) -> Any:
    if not raw or not raw.strip():
        return None
    try:
        return json.loads(raw)
    except ValueError as exc:
        raise Invalid(f"{what} must be valid JSON") from exc


async def _parsed(
    db: AsyncSession,
    user_id: str,
    file: UploadFile,
    account_id: str,
    profile: str,
    mapping: str | None,
) -> tuple[ParsedExport, bytes, str]:
    account = await import_events.broker_account(db, user_id, account_id)  # ownership before any parsing
    data = await read_upload(file, max_bytes=MAX_IMPORT_BYTES)
    name = file.filename or "export"
    spec = _json(mapping, "mapping")
    try:
        if profile == MAPPED_CODE or spec is not None:
            if spec is None:
                raise Invalid("The mapped profile needs a mapping")
            parsed = await run_in_threadpool(
                parse_export, data, name, mapping=BrokerMapping.model_validate(spec),
                account_currency=account.currency,
            )  # fmt: skip
        elif profile in PROFILES:
            parsed = await run_in_threadpool(
                parse_export, data, name, profile=PROFILES[profile], account_currency=account.currency
            )
        else:
            raise Invalid(f"Unknown profile: {profile[:40]}")
    except ParseError as exc:
        raise Invalid(str(exc)) from exc
    except ValueError as exc:  # an invalid mapping
        raise Invalid(f"Invalid mapping: {exc}") from exc
    return parsed, data, name


async def _overrides(db: AsyncSession, user_id: str, raw: str | None) -> dict[str, SymbolOverride]:
    try:
        sent = symbol_map.parse_overrides(raw)
    except ValueError as exc:
        raise Invalid(str(exc)) from exc
    return {**await symbol_map.load_overrides(db, user_id), **sent}


async def _preview(
    db: AsyncSession, user_id: str, file: UploadFile, account_id: str, profile: str,
    mapping: str | None, overrides: str | None,
) -> ImportPreview:  # fmt: skip
    parsed, _data, _name = await _parsed(db, user_id, file, account_id, profile, mapping)
    return await import_events.preview(
        db, user_id, account_id, parsed, await _overrides(db, user_id, overrides)
    )


async def _commit(
    db: AsyncSession, actor: Actor, file: UploadFile, account_id: str, profile: str,
    mapping: str | None, overrides: str | None, save_overrides: bool,
) -> ImportCommitResult:  # fmt: skip
    parsed, data, name = await _parsed(db, actor.user_id, file, account_id, profile, mapping)
    merged = await _overrides(db, actor.user_id, overrides)
    if save_overrides:
        await symbol_map.save_overrides(db, actor.user_id, merged, replace=True)
    return await import_events.commit(db, actor, account_id, parsed, merged, filename=name, data=data)


def _profiles() -> list[ProfileOut]:
    out = [
        ProfileOut(code=p.code, label=p.label, fields={k: list(v) for k, v in p.aliases.items()})
        for p in PROFILES.values()
    ]
    out.append(
        ProfileOut(code=MAPPED_CODE, label="Mapped export: you choose the columns", fields={}, mapped=True)
    )
    return out


async def _batches(db: AsyncSession, user_id: str) -> list[ImportBatchOut]:
    rows = await import_events.list_batches(db, user_id)
    return [ImportBatchOut.model_validate(r, from_attributes=True) for r in rows]


async def _put_overrides(
    db: AsyncSession, user_id: str, body: dict[str, Any], replace: bool
) -> dict[str, SymbolOverrideOut]:
    try:
        parsed = symbol_map.parse_overrides(body)
        saved = await symbol_map.save_overrides(db, user_id, parsed, replace=replace)
    except ValueError as exc:
        raise Invalid(str(exc)) from exc
    await db.commit()
    return {k: SymbolOverrideOut(ticker=v.ticker, manual=v.manual) for k, v in saved.items()}


async def _get_overrides(db: AsyncSession, user_id: str) -> dict[str, SymbolOverrideOut]:
    loaded = await symbol_map.load_overrides(db, user_id)
    return {k: SymbolOverrideOut(ticker=v.ticker, manual=v.manual) for k, v in loaded.items()}


Db = Annotated[AsyncSession, Depends(get_db)]
Upload = Annotated[UploadFile, File()]


def _user_actor(user: User) -> Actor:
    return Actor(kind=ActorKind.USER, user_id=user.id)


# ── Dashboard (session) ───────────────────────────────────────────


@router.get("/profiles", response_model=list[ProfileOut])
async def list_profiles(user: User = Depends(get_current_user)) -> list[ProfileOut]:
    return _profiles()


@router.post("/preview", response_model=ImportPreview)
async def preview_import(
    db: Db, file: Upload, account_id: Annotated[str, Form()], profile: Annotated[str, Form()] = DEFAULT_PROFILE,
    mapping: Annotated[str | None, Form()] = None, overrides: Annotated[str | None, Form()] = None,
    user: User = Depends(get_current_user),
) -> ImportPreview:  # fmt: skip
    """What the file would add, skip and leave unresolved. Writes nothing."""
    return await _preview(db, user.id, file, account_id, profile, mapping, overrides)


@router.post("/commit", response_model=ImportCommitResult)
async def commit_import(
    db: Db, file: Upload, account_id: Annotated[str, Form()], profile: Annotated[str, Form()] = DEFAULT_PROFILE,
    mapping: Annotated[str | None, Form()] = None, overrides: Annotated[str | None, Form()] = None,
    save_overrides: Annotated[bool, Form()] = False, user: User = Depends(get_current_user),
) -> ImportCommitResult:  # fmt: skip
    """Import the new events as one undoable batch. Repeating the same file adds nothing."""
    return await _commit(db, _user_actor(user), file, account_id, profile, mapping, overrides, save_overrides)


@router.get("", response_model=list[ImportBatchOut])
async def list_import_batches(db: Db, user: User = Depends(get_current_user)) -> list[ImportBatchOut]:
    return await _batches(db, user.id)


@router.delete("/{batch_id}", response_model=ImportUndoResult)
async def undo_import(batch_id: str, db: Db, user: User = Depends(get_current_user)) -> ImportUndoResult:
    return ImportUndoResult(
        batch_id=batch_id, removed=await import_events.undo(db, _user_actor(user), batch_id)
    )


@router.get("/symbol-map", response_model=dict[str, SymbolOverrideOut])
async def get_symbol_map(db: Db, user: User = Depends(get_current_user)) -> dict[str, SymbolOverrideOut]:
    return await _get_overrides(db, user.id)


@router.put("/symbol-map", response_model=dict[str, SymbolOverrideOut])
async def put_symbol_map(
    body: dict[str, Any], db: Db, replace: bool = False, user: User = Depends(get_current_user)
) -> dict[str, SymbolOverrideOut]:
    """Add (or with `replace=true` overwrite) the broker-symbol -> ticker overrides."""
    return await _put_overrides(db, user.id, body, replace)


# ── Agent API (key) ───────────────────────────────────────────────

_READ = Depends(require_key(AgentScope.READ))
_WRITE = Depends(require_key(AgentScope.WRITE))


@agent_router.get("/profiles", response_model=list[ProfileOut])
async def agent_profiles(key: Any = _READ) -> list[ProfileOut]:
    return _profiles()


@agent_router.post("/preview", response_model=ImportPreview, summary="Preview a broker export (read key)")
async def agent_preview(
    db: Db, file: Upload, account_id: Annotated[str, Form()], profile: Annotated[str, Form()] = DEFAULT_PROFILE,
    mapping: Annotated[str | None, Form()] = None, overrides: Annotated[str | None, Form()] = None,
    key: Any = _READ,
) -> ImportPreview:  # fmt: skip
    return await _preview(db, key.user_id, file, account_id, profile, mapping, overrides)


@agent_router.post("/commit", response_model=ImportCommitResult, summary="Import a broker export (write key)")
async def agent_commit(
    db: Db, file: Upload, account_id: Annotated[str, Form()], profile: Annotated[str, Form()] = DEFAULT_PROFILE,
    mapping: Annotated[str | None, Form()] = None, overrides: Annotated[str | None, Form()] = None,
    save_overrides: Annotated[bool, Form()] = False, key: Any = _WRITE,
) -> ImportCommitResult:  # fmt: skip
    return await _commit(
        db, agent_keys.actor_for_key(key), file, account_id, profile, mapping, overrides, save_overrides
    )


@agent_router.get("", response_model=list[ImportBatchOut])
async def agent_batches(db: Db, key: Any = _READ) -> list[ImportBatchOut]:
    return await _batches(db, key.user_id)


@agent_router.delete(
    "/{batch_id}", response_model=ImportUndoResult, summary="Undo an import batch (write key)"
)
async def agent_undo(batch_id: str, db: Db, key: Any = _WRITE) -> ImportUndoResult:
    removed = await import_events.undo(db, agent_keys.actor_for_key(key), batch_id)
    return ImportUndoResult(batch_id=batch_id, removed=removed)


@agent_router.get("/symbol-map", response_model=dict[str, SymbolOverrideOut])
async def agent_get_symbol_map(db: Db, key: Any = _READ) -> dict[str, SymbolOverrideOut]:
    return await _get_overrides(db, key.user_id)


@agent_router.put("/symbol-map", response_model=dict[str, SymbolOverrideOut])
async def agent_put_symbol_map(
    body: dict[str, Any], db: Db, replace: bool = False, key: Any = _WRITE
) -> dict[str, SymbolOverrideOut]:
    return await _put_overrides(db, key.user_id, body, replace)
