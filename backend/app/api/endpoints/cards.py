"""Card bills (plan B.6): list a card's bills with the bill check, resolve a mismatch, and set how a
card is paid. Amounts are exact; nothing here changes an amount."""

import datetime as dt
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import current_actor
from app.core.database import get_db
from app.core.money import MoneyOut
from app.schemas.dashboard import CreditCardAccountResponse
from app.services import card_statements
from app.services.actor import Actor

router = APIRouter(prefix="/api/cards", tags=["cards"])


class CardStatementOut(BaseModel):
    id: str
    card_account_id: str
    bank_transaction_id: str | None
    card_payment_transaction_id: str | None
    bill_date: dt.date
    amount_due: MoneyOut
    items_total: MoneyOut | None
    difference: MoneyOut | None
    covered_from: dt.date | None
    covered_to: dt.date | None
    status: str  # matched | mismatch | manual
    item_count: int
    explanation: dict[str, Any] = Field(default_factory=dict)  # likely cause of a mismatch


class ResolveRequest(BaseModel):
    card_account_id: str | None = None  # move the bill to another card of the same bank account


class SettlementRequest(BaseModel):
    """Fields left out stay as they are; `null` clears the setting."""

    settlement_account_id: str | None = None
    patterns: list[Annotated[str, Field(max_length=200)]] | None = Field(default=None, max_length=50)
    counterparty_ibans: list[Annotated[str, Field(max_length=64)]] | None = Field(default=None, max_length=50)
    # purchases come from uploaded bills: months without a bill get placeholder rows
    bills: bool | None = None


@router.get("/{card_id}/statements", response_model=list[CardStatementOut])
async def list_statements(
    card_id: str,
    actor: Actor = Depends(current_actor),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    return await card_statements.list_statements(db, actor.user_id, card_id)


@router.post("/statements/{statement_id}/resolve", response_model=CardStatementOut)
async def resolve_statement(
    statement_id: str,
    body: ResolveRequest | None = None,
    actor: Actor = Depends(current_actor),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Accept a mismatched bill as it is, clear an ambiguity flag, or move the bill to another card."""
    return await card_statements.resolve(
        db, actor.user_id, statement_id, card_account_id=body.card_account_id if body else None
    )


@router.put("/{card_id}/settlement", response_model=CreditCardAccountResponse)
async def configure_settlement(
    card_id: str,
    body: SettlementRequest,
    actor: Actor = Depends(current_actor),
    db: AsyncSession = Depends(get_db),
):
    """Set the bank account that pays this card and how its bill is recognised."""
    given = body.model_fields_set
    kwargs: dict[str, Any] = {name: getattr(body, name) for name in given}
    return await card_statements.configure_settlement(db, actor.user_id, card_id, **kwargs)
