"""Saved QR-bills: scanning a file, saving a valid bill, listing and updating them.

Parsing and the Swiss Payment Standards checks are in `qr_bill`; this module adds the file route (image or
PDF, decoded locally in a sandboxed child), the database and the per-user scope."""

from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors import qr_sandbox
from app.models.enums import QrBillStatus
from app.models.qr_bills import QrBill
from app.schemas.qr_bills import IssueOut, ParsedBill, PartyOut, QrBillUpdate
from app.services import qr_bill
from app.services.user_time import user_today

NO_QR_BILL = "No Swiss QR-bill was found in this file."


class InvalidBillError(Exception):
    def __init__(self, parsed: ParsedBill) -> None:
        self.parsed = parsed
        super().__init__("The QR-bill is not valid")


class DuplicateBillError(Exception):
    def __init__(self, bill_id: str) -> None:
        self.bill_id = bill_id
        super().__init__("This QR-bill is already saved")


class BillNotFoundError(Exception):
    pass


def _address(p: qr_bill.Party) -> str:
    if p.address_type == "K":
        parts = [p.line1, p.line2]
    else:
        parts = [
            " ".join(x for x in (p.line1, p.line2) if x),
            " ".join(x for x in (p.postal_code, p.town) if x),
        ]
    parts.append(p.country)
    return ", ".join(x for x in parts if x)


def present(data: qr_bill.QrBillData, payload: str, saved_as: str | None = None) -> ParsedBill:
    return ParsedBill(
        valid=data.valid,
        issues=[
            IssueOut(field=i.field, code=i.code, message=i.message, severity=i.severity) for i in data.issues
        ],
        payload=qr_bill.normalize_payload(payload),
        iban=data.iban,
        qr_iban=data.qr_iban,
        creditor=PartyOut(name=data.creditor.name, address=_address(data.creditor)),
        debtor=None if data.debtor.empty else PartyOut(name=data.debtor.name, address=_address(data.debtor)),
        amount=data.amount,
        currency=data.currency,
        reference_type=data.reference_type,
        reference=data.reference,
        message=data.message,
        billing_info=data.billing_info,
        already_saved_as=saved_as,
    )


async def _existing(db: AsyncSession, user_id: str, digest: str) -> str | None:
    row = await db.execute(select(QrBill.id).where(QrBill.user_id == user_id, QrBill.payload_hash == digest))
    return row.scalar_one_or_none()


async def parse_text(db: AsyncSession, user_id: str, payload: str) -> ParsedBill:
    data = qr_bill.parse(payload)
    saved = await _existing(db, user_id, qr_bill.payload_hash(payload)) if data.valid else None
    return present(data, payload, saved)


def scan_file(data: bytes) -> list[str]:
    """Payload texts of the QR-bills in an image or PDF. Raises `qr_sandbox.QrScanError`."""
    found = [t for t in qr_sandbox.scan(data) if t.lstrip().startswith("SPC")]
    if not found:
        raise qr_sandbox.QrScanError(NO_QR_BILL)
    return found


async def create(db: AsyncSession, user_id: str, payload: str, due_date: date | None) -> QrBill:
    """Save a valid bill and flush; the caller audits and commits."""
    data = qr_bill.parse(payload)
    if not data.valid:
        raise InvalidBillError(present(data, payload))
    digest = qr_bill.payload_hash(payload)
    if (found := await _existing(db, user_id, digest)) is not None:
        raise DuplicateBillError(found)
    bill = QrBill(
        user_id=user_id,
        payload_hash=digest,
        creditor_name=data.creditor.name,
        creditor_address=_address(data.creditor) or None,
        iban=data.iban,
        amount=data.amount,
        currency=data.currency,
        reference_type=data.reference_type,
        reference=data.reference or None,
        message=(" ".join(x for x in (data.message, data.billing_info) if x))[:140] or None,
        due_date=due_date,
    )
    db.add(bill)
    try:
        await db.flush()
    except IntegrityError as exc:  # a second request saved the same bill first
        raise DuplicateBillError("") from exc
    return bill


async def list_bills(db: AsyncSession, user_id: str) -> list[QrBill]:
    rows = await db.execute(
        select(QrBill)
        .where(QrBill.user_id == user_id)
        .order_by(QrBill.status.desc(), QrBill.due_date.asc().nulls_last(), QrBill.created_at.desc())
    )
    return list(rows.scalars().all())


async def _owned(db: AsyncSession, user_id: str, bill_id: str) -> QrBill:
    row = await db.execute(select(QrBill).where(QrBill.id == bill_id, QrBill.user_id == user_id))
    bill = row.scalar_one_or_none()
    if bill is None:
        raise BillNotFoundError(bill_id)
    return bill


async def update(db: AsyncSession, user_id: str, bill_id: str, body: QrBillUpdate) -> QrBill:
    bill = await _owned(db, user_id, bill_id)
    if body.status is not None and body.status != bill.status:
        bill.status = body.status
        bill.paid_on = await user_today(db, user_id) if body.status == QrBillStatus.PAID else None
    if body.clear_due_date:
        bill.due_date = None
    elif body.due_date is not None:
        bill.due_date = body.due_date
    await db.flush()
    return bill


async def delete(db: AsyncSession, user_id: str, bill_id: str) -> QrBill:
    bill = await _owned(db, user_id, bill_id)
    await db.delete(bill)
    await db.flush()
    return bill
