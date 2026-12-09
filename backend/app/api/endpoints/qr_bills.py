"""Swiss QR-bills: read one from pasted text or an uploaded image or PDF, check it against the Swiss
Payment Standards and save it as a bill to pay.

Everything is local: the payload is parsed in this process and an uploaded file is decoded by a sandboxed
child process; nothing is sent to any outside service. Session only, per user, rate limited, and saving,
changing, deleting and scanning write audit rows (never the file or the payload)."""

import asyncio

from fastapi import APIRouter, Depends, File, HTTPException, Request, Response, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import get_current_user
from app.connectors.qr_sandbox import QrScanError
from app.core.database import get_db
from app.core.ratelimit import QR_PARSE_LIMIT, QR_SCAN_LIMIT, QR_WRITE_LIMIT, limiter
from app.core.uploads import read_upload
from app.models.enums import ActorKind
from app.models.user import User
from app.schemas.qr_bills import (
    ParsedBill,
    PayloadIn,
    QrBillCreate,
    QrBillOut,
    QrBillUpdate,
    ScanOut,
)
from app.services import audit, qr_bills

router = APIRouter(prefix="/api/dashboard/qr-bills", tags=["qr-bills"])

MAX_SCAN_BYTES = 8 * 1024 * 1024
# One decoder child at a time for the whole API: each may use PDF_PARSE_MEMORY_MB, and the blocking
# subprocess call runs in a thread so it never stalls the event loop.
_SCAN_SLOTS = asyncio.Semaphore(1)


async def _audit(
    db: AsyncSession, user: User, action: str, bill_id: str | None, after: dict | None = None
) -> None:
    await audit.record(
        db,
        action=action,
        actor_kind=ActorKind.USER,
        user_id=user.id,
        actor_email=user.email,
        entity_type="qr_bill" if bill_id else None,
        entity_id=bill_id,
        after=after,
    )


@router.post("/parse", response_model=ParsedBill)
@limiter.limit(QR_PARSE_LIMIT)
async def parse_text(
    request: Request,
    body: PayloadIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ParsedBill:
    """Check pasted QR-bill text. Never saves; problems are in `issues`, not an error status."""
    return await qr_bills.parse_text(db, user.id, body.payload)


@router.post("/scan", response_model=ScanOut)
@limiter.limit(QR_SCAN_LIMIT)
async def scan(
    request: Request,
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ScanOut:
    """Find the QR-bill in an uploaded image (PNG, JPEG, ...) or PDF and check it. Never saves."""
    data = await read_upload(file, MAX_SCAN_BYTES)
    try:
        async with _SCAN_SLOTS:
            texts = await asyncio.to_thread(qr_bills.scan_file, data)
    except QrScanError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    parsed = [await qr_bills.parse_text(db, user.id, t) for t in texts]
    await _audit(db, user, "qr_bill.scanned", None, {"found": len(parsed)})
    await db.commit()
    return ScanOut(bills=parsed)


@router.get("", response_model=list[QrBillOut])
async def list_bills(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return [QrBillOut.model_validate(b) for b in await qr_bills.list_bills(db, user.id)]


@router.post("", response_model=QrBillOut, status_code=201)
@limiter.limit(QR_WRITE_LIMIT)
async def create_bill(
    request: Request,
    body: QrBillCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> QrBillOut:
    """Save a valid QR-bill as a bill to pay. A payload with errors is refused (422, with the issues)."""
    try:
        bill = await qr_bills.create(db, user.id, body.payload, body.due_date)
    except qr_bills.InvalidBillError as exc:
        raise HTTPException(status_code=422, detail=exc.parsed.model_dump(mode="json")) from None
    except qr_bills.DuplicateBillError as exc:
        raise HTTPException(
            status_code=409, detail={"message": "This QR-bill is already saved", "id": exc.bill_id}
        ) from None
    await _audit(
        db,
        user,
        "qr_bill.created",
        bill.id,
        {"currency": bill.currency, "has_amount": bill.amount is not None},
    )
    await db.commit()
    return QrBillOut.model_validate(bill)


@router.patch("/{bill_id}", response_model=QrBillOut)
@limiter.limit(QR_WRITE_LIMIT)
async def update_bill(
    request: Request,
    bill_id: str,
    body: QrBillUpdate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> QrBillOut:
    try:
        bill = await qr_bills.update(db, user.id, bill_id, body)
    except qr_bills.BillNotFoundError:
        raise HTTPException(status_code=404, detail="Bill not found") from None
    await _audit(db, user, "qr_bill.updated", bill.id, {"status": bill.status})
    await db.commit()
    return QrBillOut.model_validate(bill)


@router.delete("/{bill_id}", status_code=204)
@limiter.limit(QR_WRITE_LIMIT)
async def delete_bill(
    request: Request,
    bill_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    try:
        bill = await qr_bills.delete(db, user.id, bill_id)
    except qr_bills.BillNotFoundError:
        raise HTTPException(status_code=404, detail="Bill not found") from None
    await _audit(db, user, "qr_bill.deleted", bill.id)
    await db.commit()
    return Response(status_code=204)
