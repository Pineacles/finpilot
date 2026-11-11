from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import get_current_user
from app.core.database import get_db
from app.core.uploads import read_upload
from app.models.enums import ActorKind
from app.models.user import User
from app.schemas.import_profile import (
    CsvPreviewResponse,
    ImportProfileCreate,
    ImportProfileResponse,
)
from app.services import import_profile_service, imports
from app.services.actor import Actor
from app.services.defaults import seed_merchants
from app.services.import_profile_service import ImportProfileNotFoundError

router = APIRouter(prefix="/api/import", tags=["import"])


def _actor(user: User) -> Actor:
    return Actor(kind=ActorKind.USER, user_id=user.id)


@router.post("/csv")
async def upload_file(
    file: UploadFile = File(...),
    account_id: str = Form(default=""),
    use_ai: bool = Form(default=True),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Import a bank or card statement (camt.053 XML, Valiant/PostFinance CSV, Viseca CSV, PDF).

    Compatibility route of the current UI; the result keeps its historical keys. New code uses
    `POST /api/imports`, which reports every statement of the file separately.
    """
    if not file.filename:
        raise HTTPException(status_code=400, detail="No file provided")
    imports.check_legacy_extension(file.filename)
    raw = await read_upload(file)
    report = await imports.import_file(
        db,
        _actor(user),
        filename=file.filename,
        data=raw,
        account_id=account_id or None,
        use_ai=use_ai,
    )
    return imports.legacy_result(report)


@router.post("/seed-merchants")
async def trigger_seed_merchants(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Seed the merchant database with Swiss defaults."""
    await seed_merchants(db, user.id)
    return {"status": "ok", "message": "Merchants seeded"}


# ── Generic CSV column-mapper import ────────────────────────────────
# For any CSV format without its own connector (e.g. a Cumulus/Cembra card export): preview the
# columns, let the user map them, then import through the same pipeline (`generic_csv` connector).


@router.post("/csv/preview", response_model=CsvPreviewResponse)
async def preview_csv_file(
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
):
    """Sniff delimiter/encoding and return the header + first ~10 rows so the
    frontend can render a column-mapping UI."""
    return imports.preview_csv(await read_upload(file))


@router.post("/csv/mapped")
async def import_mapped_csv(
    file: UploadFile = File(...),
    account_id: str = Form(...),
    mapping: str = Form(..., description="JSON-encoded ColumnMappingSchema"),
    use_ai: bool = Form(default=True),
    save_as_profile_name: str | None = Form(default=None),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Import a CSV using an explicit user-supplied column mapping."""
    raw = await read_upload(file)
    return await imports.import_mapped(
        db,
        _actor(user),
        filename=file.filename or "mapped.csv",
        data=raw,
        account_id=account_id,
        mapping_json=mapping,
        use_ai=use_ai,
        save_as_profile_name=save_as_profile_name,
    )


# ── ImportProfile CRUD (saved column mappings) ──────────────────────


@router.get("/profiles", response_model=list[ImportProfileResponse])
async def list_import_profiles(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await import_profile_service.list_profiles(db, user.id)


@router.post("/profiles", response_model=ImportProfileResponse)
async def create_import_profile(
    body: ImportProfileCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await import_profile_service.create_profile(
        db, user.id, body.name, body.account_id, body.mapping.model_dump()
    )


@router.delete("/profiles/{profile_id}")
async def delete_import_profile(
    profile_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    try:
        await import_profile_service.delete_profile(db, user.id, profile_id)
    except ImportProfileNotFoundError:
        raise HTTPException(status_code=404, detail="Import profile not found")
    return {"status": "deleted", "id": profile_id}
