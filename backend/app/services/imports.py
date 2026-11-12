"""Import service: upload entry point and the batch history (routers call these)."""

from __future__ import annotations

import json

from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors import generic_csv
from app.connectors.base import ColumnMapping, ParseError, ParseOptions
from app.core.errors import Invalid
from app.ingest.pipeline import UnsupportedFormat, ingest_statement_file, preview_statement_file
from app.ingest.report import ImportReport, StatementReport
from app.models.account import Account
from app.models.ledger import ImportBatch
from app.schemas.agent import StatementPreview
from app.schemas.import_profile import ColumnMappingSchema, CsvPreviewResponse
from app.schemas.imports import BatchDetail, BatchSummary
from app.services import import_profile_service
from app.services.actor import Actor
from app.services.defaults import seed_defaults
from app.services.ownership import get_owned

MAX_LIST = 200


async def import_file(
    db: AsyncSession,
    actor: Actor,
    *,
    filename: str,
    data: bytes,
    account_id: str | None = None,
    connector_code: str | None = None,
    use_ai: bool = False,
    mapping: ColumnMapping | None = None,
) -> ImportReport:
    """Import an uploaded file for the actor's user (default categories are created first)."""
    if not filename:
        raise Invalid("No file provided")
    if account_id:
        await get_owned(db, Account, actor.user_id, account_id)  # 404 before anything is written
    await seed_defaults(db, actor.user_id)
    return await ingest_statement_file(
        db,
        actor,
        data=data,
        filename=filename,
        account_id=account_id,
        connector_code=connector_code,
        use_ai=use_ai,
        mapping=mapping,
    )


async def preview_file(
    db: AsyncSession,
    actor: Actor,
    *,
    filename: str,
    data: bytes,
    account_id: str | None = None,
    connector_code: str | None = None,
    mapping: ColumnMapping | None = None,
) -> StatementPreview:
    """What importing this file would do (any statement format), with nothing written. A CSV that no
    connector recognises is not an error here: its layout is returned to build a `mapping` from."""
    if not filename:
        raise Invalid("No file provided")
    try:
        return await preview_statement_file(
            db,
            actor,
            data=data,
            filename=filename,
            account_id=account_id,
            connector_code=connector_code,
            mapping=mapping,
        )
    except UnsupportedFormat:
        if (
            connector_code is not None
            or mapping is not None
            or not filename.lower().endswith((".csv", ".tsv"))
        ):
            raise
        layout = CsvPreviewResponse.model_validate(preview_csv(data))
        return StatementPreview(
            filename=filename,
            connector="",
            format="unknown",
            duplicate_file=False,
            recognized=False,
            csv_layout=layout,
            statements=[],
        )


def parse_mapping(raw: str | None) -> ColumnMapping | None:
    """The JSON column mapping of an upload form (generic CSV only); `Invalid` when it does not fit."""
    if not raw:
        return None
    try:
        return ColumnMapping(**ColumnMappingSchema.model_validate_json(raw).model_dump())
    except ValueError as exc:
        raise Invalid(f"Invalid mapping: {exc}") from exc


async def count_batches(db: AsyncSession, user_id: str) -> int:
    return int(
        (
            await db.execute(select(func.count(ImportBatch.id)).where(ImportBatch.user_id == user_id))
        ).scalar_one()
    )


async def list_batches(
    db: AsyncSession, user_id: str, *, limit: int = 50, offset: int = 0
) -> list[BatchSummary]:
    rows = (
        (
            await db.execute(
                select(ImportBatch)
                .where(ImportBatch.user_id == user_id)
                .order_by(desc(ImportBatch.created_at), ImportBatch.part_index, ImportBatch.id)
                .limit(min(limit, MAX_LIST))
                .offset(offset)
            )
        )
        .scalars()
        .all()
    )
    return [BatchSummary.model_validate(r) for r in rows]


async def get_batch(db: AsyncSession, user_id: str, batch_id: str) -> BatchDetail:
    """One batch with its report; 404 for an unknown or foreign id."""
    row = await get_owned(db, ImportBatch, user_id, batch_id)
    detail = BatchDetail.model_validate(row)
    payload = dict(row.report or {})
    payload.pop("parts_total", None)
    if payload:
        report = StatementReport.model_validate(payload)
        report.batch_id = row.id
        report.status = row.status
        report.reconciliation = row.reconciliation
        report.reconciliation_diff = row.reconciliation_diff
        report.adjustment = row.adjustment_amount
        report.adjustment_reason = row.adjustment_reason
        detail.report = report
    return detail


LEGACY_EXTENSIONS = ("csv", "tsv", "xml", "pdf")
_ENCODINGS = ("utf-8-sig", "utf-8", "iso-8859-1", "cp1252")


def legacy_result(report: ImportReport) -> dict[str, object]:
    """The `/api/import/csv` response. A file whose every statement failed is a 400 with the reason."""
    if report.statements and all(s.status == "failed" for s in report.statements):
        raise Invalid(report.statements[0].error or "The file could not be imported")
    return report.legacy_response()


def check_legacy_extension(filename: str) -> None:
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in LEGACY_EXTENSIONS:
        raise Invalid("File must be .csv, .tsv, .xml, or .pdf")


def preview_csv(raw: bytes) -> dict[str, object]:
    """Header and first rows of an unrecognised CSV, for the column-mapping screen."""
    try:
        preview = generic_csv.preview(raw, ParseOptions())
    except ParseError as exc:
        raise Invalid(str(exc)) from exc
    encoding = next((e for e in _ENCODINGS if _decodes(raw, e)), "utf-8")
    return {**preview, "encoding": encoding}


def _decodes(raw: bytes, encoding: str) -> bool:
    try:
        raw.decode(encoding)
    except UnicodeDecodeError:
        return False
    return True


async def import_mapped(
    db: AsyncSession,
    actor: Actor,
    *,
    filename: str,
    data: bytes,
    account_id: str,
    mapping_json: str,
    use_ai: bool = False,
    save_as_profile_name: str | None = None,
) -> dict[str, object]:
    """Import a CSV with a user-supplied column mapping into an account the caller owns."""
    try:
        schema = ColumnMappingSchema(**json.loads(mapping_json))
    except (json.JSONDecodeError, TypeError, ValueError) as exc:
        raise Invalid(f"Invalid mapping: {exc}") from exc
    account = await get_owned(db, Account, actor.user_id, account_id)
    try:
        mapping = ColumnMapping(**{**schema.model_dump(), "currency": account.currency})
    except ValueError as exc:
        raise Invalid(str(exc)) from exc
    report = await import_file(
        db,
        actor,
        filename=filename,
        data=data,
        account_id=account.id,
        connector_code="generic_csv",
        use_ai=use_ai,
        mapping=mapping,
    )
    if not report.duplicate_file and report.total("rows_total") == 0:
        raise Invalid("No rows matched the given mapping")
    result = legacy_result(report)
    if save_as_profile_name:
        await import_profile_service.create_profile(
            db, actor.user_id, save_as_profile_name, account.id, schema.model_dump()
        )
        result["saved_profile"] = save_as_profile_name
    return result
