"""Agent API: statement imports (upload, history, a CSV preview) and the mail poll."""

from typing import Annotated

from fastapi import APIRouter, File, Form, UploadFile

from app.api.endpoints.agent._common import Db, Paging, Read, Write
from app.core.uploads import read_upload
from app.ingest.report import ImportReport
from app.schemas.agent import AgentBatchSummary, Page, StatementPreview
from app.schemas.imports import BatchDetail
from app.schemas.sync import MailPollResponse
from app.services import accounts as account_service
from app.services import imports
from app.services.agent import limits, ops
from app.services.agent.idempotency import run_committing

router = APIRouter(tags=["agent-imports"])


@router.get("/imports", response_model=Page[AgentBatchSummary], summary="Import history")
async def list_imports(ctx: Read, db: Db, page: Paging) -> Page[AgentBatchSummary]:
    """Imported statements newest first (creation, part, id). Each has its reconciliation check and
    the `currency` of its account."""
    currencies = await account_service.currency_map(db, ctx.user_id)
    items = [
        AgentBatchSummary(**b.model_dump(), currency=currencies.get(b.account_id or ""))
        for b in await imports.list_batches(db, ctx.user_id, limit=page.limit, offset=page.offset)
    ]
    return Page.of(items, await imports.count_batches(db, ctx.user_id), page.limit, page.offset)


@router.get("/imports/{batch_id}", response_model=BatchDetail, summary="One imported statement")
async def get_import(batch_id: str, ctx: Read, db: Db) -> BatchDetail:
    """One statement with its report (what was added, merged, skipped, the balance check)."""
    return await imports.get_batch(db, ctx.user_id, batch_id)


@router.post("/imports/preview", response_model=StatementPreview, summary="Preview a statement file")
async def preview_statement(
    ctx: Write,
    db: Db,
    file: Annotated[UploadFile, File()],
    account_id: Annotated[str | None, Form()] = None,
    connector: Annotated[str | None, Form()] = None,
    mapping: Annotated[str | None, Form(description="JSON column mapping, generic CSV only")] = None,
) -> StatementPreview:
    """What importing the file would do, for every format `POST /imports` accepts (camt.053 XML, the bank
    and card CSVs, PostFinance CSV and PDF, a mapped CSV): rows that would be added, merged into pending
    rows, skipped as duplicates or flagged for review, and the balance check. The real pipeline runs
    inside a transaction that is always rolled back: nothing is stored, no AI step, no job, no audit row.
    A CSV no connector recognises comes back with `recognized=false` and its `csv_layout` (delimiter,
    encoding, header, first rows) to build the `mapping`. It parses an untrusted file, so it needs a `write` key."""
    raw = await read_upload(file, max_bytes=limits.MAX_UPLOAD_MB * 1024 * 1024)
    return await imports.preview_file(
        db,
        ctx.actor,
        filename=file.filename or "",
        data=raw,
        account_id=account_id or None,
        connector_code=connector or None,
        mapping=imports.parse_mapping(mapping),
    )


@router.post("/imports", response_model=ImportReport, summary="Import a statement file")
async def upload_statement(
    ctx: Write,
    db: Db,
    file: Annotated[UploadFile, File()],
    account_id: Annotated[str | None, Form()] = None,
    connector: Annotated[str | None, Form()] = None,
    mapping: Annotated[str | None, Form(description="JSON column mapping, generic CSV only")] = None,
    use_ai: Annotated[bool, Form()] = False,
) -> dict[str, object]:
    """Import a statement file (camt.053 XML, Valiant or Viseca CSV, PostFinance, a mapped CSV). The
    same file twice does nothing (`duplicate_file`); a failing statement does not discard the others in
    the file. Audited by the import; honours `Idempotency-Key`."""
    raw = await read_upload(file, max_bytes=limits.MAX_UPLOAD_MB * 1024 * 1024)
    fingerprint = ctx.file_fingerprint(
        raw, account_id=account_id, connector=connector, mapping=mapping, use_ai=use_ai
    )
    return await run_committing(
        db,
        ctx,
        fingerprint,
        lambda: imports.import_file(
            db,
            ctx.actor,
            filename=file.filename or "",
            data=raw,
            account_id=account_id or None,
            connector_code=connector or None,
            use_ai=use_ai,
            mapping=imports.parse_mapping(mapping),
        ),
    )


@router.post("/mail/poll", response_model=MailPollResponse, summary="Poll the mailbox now")
async def poll_mail(ctx: Write, db: Db) -> dict[str, object]:
    """Poll the configured mailbox for bank notifications now (ignoring the interval). Rate limited
    like every write; the user configures the mailbox, the agent only triggers it."""
    return await run_committing(db, ctx, ctx.fingerprint({}), lambda: ops.poll_mail(db, ctx.actor))
