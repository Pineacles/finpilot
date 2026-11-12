"""Statement import endpoints: upload, history, and the connector list.

`POST /api/imports` takes one file (a camt.053 file can hold several statements) and answers with
what happened to each statement. Browser session only: an assistant uses `POST /api/agent/imports`.
"""

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import current_actor
from app.core.database import get_db
from app.core.uploads import read_upload
from app.ingest.report import ImportReport
from app.schemas.agent import StatementPreview
from app.schemas.imports import BatchDetail, BatchSummary
from app.services import imports
from app.services.actor import Actor

router = APIRouter(prefix="/api/imports", tags=["imports"])


@router.post("", response_model=ImportReport)
async def upload_statement(
    file: UploadFile = File(...),
    account_id: str | None = Form(default=None),
    connector: str | None = Form(default=None),
    use_ai: bool = Form(default=False),
    mapping: str | None = Form(default=None, description="JSON column mapping, generic CSV only"),
    actor: Actor = Depends(current_actor),
    db: AsyncSession = Depends(get_db),
) -> ImportReport:
    """Import a statement file. Same file twice does nothing (`duplicate_file`); one failing
    statement does not discard the others in the file."""
    raw = await read_upload(file)
    return await imports.import_file(
        db,
        actor,
        filename=file.filename or "",
        data=raw,
        account_id=account_id or None,
        connector_code=connector or None,
        use_ai=use_ai,
        mapping=imports.parse_mapping(mapping),
    )


@router.post("/preview", response_model=StatementPreview)
async def preview_statement(
    file: UploadFile = File(...),
    account_id: str | None = Form(default=None),
    connector: str | None = Form(default=None),
    mapping: str | None = Form(default=None, description="JSON column mapping, generic CSV only"),
    actor: Actor = Depends(current_actor),
    db: AsyncSession = Depends(get_db),
) -> StatementPreview:
    """What importing the file would do (dry run for the import screen): nothing is stored."""
    raw = await read_upload(file)
    return await imports.preview_file(
        db,
        actor,
        filename=file.filename or "",
        data=raw,
        account_id=account_id or None,
        connector_code=connector or None,
        mapping=imports.parse_mapping(mapping),
    )


@router.get("", response_model=list[BatchSummary])
async def list_imports(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=1_000_000),
    actor: Actor = Depends(current_actor),
    db: AsyncSession = Depends(get_db),
) -> list[BatchSummary]:
    return await imports.list_batches(db, actor.user_id, limit=limit, offset=offset)


@router.get("/{batch_id}", response_model=BatchDetail)
async def get_import(
    batch_id: str,
    actor: Actor = Depends(current_actor),
    db: AsyncSession = Depends(get_db),
) -> BatchDetail:
    return await imports.get_batch(db, actor.user_id, batch_id)
