"""Data export for the signed-in user. Session only: an agent key cannot reach these routes.

`GET /api/export/transactions.csv` takes the filters of the Activity list, `GET /api/export/all.zip`
takes none. Both stream, both write an audit row first, and both are rate limited."""

from collections.abc import AsyncIterator
from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import get_current_user
from app.core import clock
from app.core.database import get_db
from app.core.ratelimit import EXPORT_ARCHIVE_LIMIT, EXPORT_LIMIT, limiter
from app.models.enums import ActorKind
from app.models.user import User
from app.services import audit, export
from app.services.transaction_service import TransactionFilter

router = APIRouter(prefix="/api/export", tags=["export"])

_HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}


def _disposition(prefix: str, extension: str) -> dict[str, str]:
    name = f"{prefix}-{clock.utcnow().date().isoformat()}.{extension}"
    return {**_HEADERS, "Content-Disposition": f'attachment; filename="{name}"'}


@router.get("/transactions.csv")
@limiter.limit(EXPORT_LIMIT)
async def export_transactions_csv(
    request: Request,
    category_id: str | None = None,
    include_children: bool = False,
    merchant: str | None = None,
    spending_only: bool = False,
    account_id: str | None = None,
    uncategorized: bool = False,
    transfers: bool | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    search: str | None = None,
    status: Literal["pending", "booked", "void"] | None = None,
    needs_review: bool | None = None,
    bom: bool = False,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> StreamingResponse:
    """The transactions the list would show for these filters, as CSV (UTF-8, `bom=true` adds a byte
    order mark for spreadsheet programs)."""
    flt = TransactionFilter(
        category_id=category_id,
        include_children=include_children,
        merchant=merchant,
        spending_only=spending_only,
        account_id=account_id,
        uncategorized=uncategorized,
        transfers=transfers,
        from_date=from_date,
        to_date=to_date,
        search=search,
        status=status,
        needs_review=needs_review,
    )
    filters = {k: str(v)[:200] for k, v in request.query_params.items() if k != "bom"}
    await audit.record(
        db,
        action="export.transactions_csv",
        actor_kind=ActorKind.USER,
        user_id=user.id,
        actor_email=user.email,
        after={"filters": filters},
    )
    await db.commit()

    async def body() -> AsyncIterator[bytes]:
        async for chunk in export.transactions_csv(db, user.id, flt, bom=bom):
            yield chunk

    return StreamingResponse(
        body(), media_type="text/csv; charset=utf-8", headers=_disposition("finpilot-transactions", "csv")
    )


@router.get("/all.zip")
@limiter.limit(EXPORT_ARCHIVE_LIMIT)
async def export_all_zip(
    request: Request,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> StreamingResponse:
    """Everything the user owns as one ZIP of JSON files with a manifest. See docs/export.md."""
    await audit.record(
        db,
        action="export.account_zip",
        actor_kind=ActorKind.USER,
        user_id=user.id,
        actor_email=user.email,
    )
    await db.commit()

    async def body() -> AsyncIterator[bytes]:
        async for chunk in export.account_zip(db, user.id):
            yield chunk

    return StreamingResponse(
        body(), media_type="application/zip", headers=_disposition("finpilot-export", "zip")
    )
