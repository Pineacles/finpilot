"""Broker export import for the dashboard: preview, commit, undo and the symbol overrides.

The same handlers exist on the agent API (`api/endpoints/agent/portfolio.py`: `read` key for previews
and reads, `write` key for commit, undo and saving overrides); both call `services.portfolio.import_flow`.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import get_current_user
from app.core.database import get_db
from app.core.uploads import read_upload
from app.models.enums import ActorKind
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
from app.services.portfolio import import_flow

router = APIRouter(prefix="/api/dashboard/portfolio/imports", tags=["portfolio-import"])

Db = Annotated[AsyncSession, Depends(get_db)]
Upload = Annotated[UploadFile, File()]


def _user_actor(user: User) -> Actor:
    return Actor(kind=ActorKind.USER, user_id=user.id)


@router.get("/profiles", response_model=list[ProfileOut])
async def list_profiles(user: User = Depends(get_current_user)) -> list[ProfileOut]:
    return import_flow.profiles()


@router.post("/preview", response_model=ImportPreview)
async def preview_import(
    db: Db, file: Upload, account_id: Annotated[str, Form()],
    profile: Annotated[str, Form()] = import_flow.DEFAULT_PROFILE,
    mapping: Annotated[str | None, Form()] = None, overrides: Annotated[str | None, Form()] = None,
    user: User = Depends(get_current_user),
) -> ImportPreview:  # fmt: skip
    """What the file would add, skip and leave unresolved. Writes nothing."""
    await import_flow.check_account(db, user.id, account_id)
    data = await read_upload(file, max_bytes=import_flow.MAX_IMPORT_BYTES)
    return await import_flow.preview(
        db, user.id, data=data, name=file.filename or "export", account_id=account_id,
        profile=profile, mapping=mapping, overrides=overrides,
    )  # fmt: skip


@router.post("/commit", response_model=ImportCommitResult)
async def commit_import(
    db: Db, file: Upload, account_id: Annotated[str, Form()],
    profile: Annotated[str, Form()] = import_flow.DEFAULT_PROFILE,
    mapping: Annotated[str | None, Form()] = None, overrides: Annotated[str | None, Form()] = None,
    save_overrides: Annotated[bool, Form()] = False, user: User = Depends(get_current_user),
) -> ImportCommitResult:  # fmt: skip
    """Import the new events as one undoable batch. Repeating the same file adds nothing."""
    await import_flow.check_account(db, user.id, account_id)
    data = await read_upload(file, max_bytes=import_flow.MAX_IMPORT_BYTES)
    return await import_flow.commit(
        db, _user_actor(user), data=data, name=file.filename or "export", account_id=account_id,
        profile=profile, mapping=mapping, overrides=overrides, save_overrides=save_overrides,
    )  # fmt: skip


@router.get("", response_model=list[ImportBatchOut])
async def list_import_batches(db: Db, user: User = Depends(get_current_user)) -> list[ImportBatchOut]:
    return await import_flow.batches(db, user.id)


@router.delete("/{batch_id}", response_model=ImportUndoResult)
async def undo_import(batch_id: str, db: Db, user: User = Depends(get_current_user)) -> ImportUndoResult:
    return ImportUndoResult(
        batch_id=batch_id, removed=await import_flow.undo(db, _user_actor(user), batch_id)
    )


@router.get("/symbol-map", response_model=dict[str, SymbolOverrideOut])
async def get_symbol_map(db: Db, user: User = Depends(get_current_user)) -> dict[str, SymbolOverrideOut]:
    return await import_flow.get_overrides(db, user.id)


@router.put("/symbol-map", response_model=dict[str, SymbolOverrideOut])
async def put_symbol_map(
    body: dict[str, Any], db: Db, replace: bool = False, user: User = Depends(get_current_user)
) -> dict[str, SymbolOverrideOut]:
    """Add (or with `replace=true` overwrite) the broker-symbol -> ticker overrides."""
    return await import_flow.put_overrides(db, user.id, body, replace)
