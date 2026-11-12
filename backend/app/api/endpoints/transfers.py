"""Move money between the user's own accounts (session auth, CSRF by Origin like every browser route)."""

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import get_current_user
from app.core.database import get_db
from app.models.user import User
from app.schemas.finance import TransferCreate, TransferResponse
from app.services import transaction_service, transfers
from app.services.agent import limits

router = APIRouter(prefix="/api/transfers", tags=["transfers"])

_PRINTABLE = frozenset(range(0x21, 0x7F))


def _idempotency_key(raw: str | None) -> str | None:
    if raw is None or raw == "":
        return None
    if len(raw) > limits.IDEMPOTENCY_KEY_MAX or any(ord(c) not in _PRINTABLE for c in raw):
        raise HTTPException(
            status_code=422,
            detail=f"Idempotency-Key must be 1 to {limits.IDEMPOTENCY_KEY_MAX} printable ASCII characters",
        )
    return raw


async def _response(db: AsyncSession, user_id: str, transfer: transfers.Transfer) -> TransferResponse:
    out_leg = await transaction_service.get_transaction(db, user_id, transfer.out_leg.id)
    in_leg = await transaction_service.get_transaction(db, user_id, transfer.in_leg.id)
    return TransferResponse(id=transfer.id, created=transfer.created, out_leg=out_leg, in_leg=in_leg)


@router.post("", response_model=TransferResponse, status_code=201)
async def create_transfer(
    body: TransferCreate,
    response: Response,
    idempotency_key: str | None = Header(default=None),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> TransferResponse:
    """Money out of one account and into another: two linked `transfer` rows that never count as
    spending or income. Honours `Idempotency-Key` (a repeat answers 200 with the existing transfer).
    Delete the transfer to undo it (both legs go)."""
    key = _idempotency_key(idempotency_key)
    transfer = await transfers.create_transfer(
        db,
        user.id,
        transfers.TransferInput(
            from_account_id=body.from_account_id,
            to_account_id=body.to_account_id,
            amount=body.amount,
            date=body.date,
            notes=body.notes,
        ),
        key,
    )
    await db.commit()
    if not transfer.created:
        response.status_code = 200
    return await _response(db, user.id, transfer)


@router.delete("/{transfer_id}", status_code=204)
async def delete_transfer(
    transfer_id: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
) -> None:
    await transfers.delete_transfer(db, user.id, transfer_id)
    await db.commit()
