"""Agent API: the portfolio, the watchlist, and the broker export import (preview, commit, undo)."""

from typing import Annotated, Any

from fastapi import APIRouter, File, Form, UploadFile

from app.api.endpoints.agent._common import Db, Paging, Read, Write
from app.core.uploads import read_upload
from app.schemas.agent import Page
from app.schemas.portfolio import PortfolioResponse
from app.schemas.portfolio_import import (
    ImportBatchOut,
    ImportCommitResult,
    ImportPreview,
    ImportUndoResult,
    ProfileOut,
    SymbolOverrideOut,
)
from app.schemas.watchlist import WatchlistItemOut
from app.services.agent.idempotency import run_committing
from app.services.agent.paging import slice_page
from app.services.market import watchlist as watchlist_service
from app.services.portfolio import import_flow
from app.services.portfolio import valuation as valuation_svc

router = APIRouter(tags=["agent-portfolio"])

Upload = Annotated[UploadFile, File()]
AccountForm = Annotated[str, Form()]
ProfileForm = Annotated[str, Form()]
OptionalForm = Annotated[str | None, Form()]


@router.get("/portfolio", response_model=PortfolioResponse, summary="Portfolio holdings")
async def get_portfolio(ctx: Read, db: Db) -> dict[str, Any]:
    """Holdings with live prices, base-currency conversion, asset type, staleness flags and a
    `warnings` list for any failed price or FX lookup (never silent). Same as the dashboard."""
    return await valuation_svc.get_portfolio(db, ctx.user_id)


@router.get("/watchlist", response_model=Page[WatchlistItemOut], summary="Watchlist")
async def get_watchlist(ctx: Read, db: Db, page: Paging) -> Page[WatchlistItemOut]:
    """Symbols the user tracks, oldest first: live price and day change only, no recommendations."""
    items = [
        WatchlistItemOut.model_validate(i) for i in await watchlist_service.list_watchlist(db, ctx.user_id)
    ]
    return slice_page(items, page.limit, page.offset)


@router.get("/portfolio/imports/profiles", response_model=list[ProfileOut], summary="Broker export profiles")
async def list_import_profiles(ctx: Read) -> list[ProfileOut]:
    """The export formats the broker import understands (and the `mapped` profile for any other)."""
    return import_flow.profiles()


@router.post("/portfolio/imports/preview", response_model=ImportPreview, summary="Preview a broker export")
async def preview_import(
    ctx: Write,
    db: Db,
    file: Upload,
    account_id: AccountForm,
    profile: ProfileForm = import_flow.DEFAULT_PROFILE,
    mapping: OptionalForm = None,
    overrides: OptionalForm = None,
) -> ImportPreview:
    """What the file would add, skip and leave unresolved. Writes nothing, but it parses an untrusted file, so it needs a `write` key."""
    await import_flow.check_account(db, ctx.user_id, account_id)
    data = await read_upload(file, max_bytes=import_flow.MAX_IMPORT_BYTES)
    return await import_flow.preview(
        db,
        ctx.user_id,
        data=data,
        name=file.filename or "export",
        account_id=account_id,
        profile=profile,
        mapping=mapping,
        overrides=overrides,
    )


@router.post("/portfolio/imports/commit", response_model=ImportCommitResult, summary="Import a broker export")
async def commit_import(
    ctx: Write,
    db: Db,
    file: Upload,
    account_id: AccountForm,
    profile: ProfileForm = import_flow.DEFAULT_PROFILE,
    mapping: OptionalForm = None,
    overrides: OptionalForm = None,
    save_overrides: Annotated[bool, Form()] = False,
) -> dict[str, object]:
    """Import the new events as ONE undoable batch (undo: `DELETE /portfolio/imports/{batch_id}`).
    Repeating the same file adds nothing. Audited; honours `Idempotency-Key`."""
    await import_flow.check_account(db, ctx.user_id, account_id)
    data = await read_upload(file, max_bytes=import_flow.MAX_IMPORT_BYTES)
    fingerprint = ctx.file_fingerprint(
        data,
        account_id=account_id,
        profile=profile,
        mapping=mapping,
        overrides=overrides,
        save=save_overrides,
    )
    return await run_committing(
        db,
        ctx,
        fingerprint,
        lambda: import_flow.commit(
            db,
            ctx.actor,
            data=data,
            name=file.filename or "export",
            account_id=account_id,
            profile=profile,
            mapping=mapping,
            overrides=overrides,
            save_overrides=save_overrides,
        ),
    )


@router.get("/portfolio/imports", response_model=Page[ImportBatchOut], summary="Broker import batches")
async def list_import_batches(ctx: Read, db: Db, page: Paging) -> Page[ImportBatchOut]:
    """Broker import batches newest first (at most the 50 most recent exist in this list)."""
    return slice_page(await import_flow.batches(db, ctx.user_id), page.limit, page.offset)


@router.delete(
    "/portfolio/imports/{batch_id}", response_model=ImportUndoResult, summary="Undo a broker import"
)
async def undo_import(batch_id: str, ctx: Write, db: Db) -> dict[str, object]:
    """Remove exactly the rows of that batch and rebuild the positions they touched. Refused (409)
    when later trades depend on them. Audited."""

    async def undo() -> ImportUndoResult:
        return ImportUndoResult(batch_id=batch_id, removed=await import_flow.undo(db, ctx.actor, batch_id))

    return await run_committing(db, ctx, ctx.fingerprint({"batch": batch_id}), undo)


@router.get(
    "/portfolio/imports/symbol-map",
    response_model=dict[str, SymbolOverrideOut],
    summary="Broker symbol overrides",
)
async def get_symbol_map(ctx: Read, db: Db) -> dict[str, SymbolOverrideOut]:
    """The saved broker-symbol to ticker overrides."""
    return await import_flow.get_overrides(db, ctx.user_id)


@router.put(
    "/portfolio/imports/symbol-map",
    response_model=dict[str, SymbolOverrideOut],
    summary="Save broker symbol overrides",
)
async def put_symbol_map(
    body: dict[str, Any], ctx: Write, db: Db, replace: bool = False
) -> dict[str, SymbolOverrideOut]:
    """Add (or with `replace=true` overwrite) broker-symbol to ticker overrides."""
    return await import_flow.put_overrides(db, ctx.user_id, body, replace)
