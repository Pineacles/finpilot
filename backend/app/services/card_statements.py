"""Card bills for the API and the review queue (plan B.6), on top of `ingest.settle`.

Reads list a card's bills with the cause of a mismatch. Writes are the owner's decisions: accept a
mismatched bill (`resolve`), move a bill to another card, and configure which bank account pays a
card and how its bill is recognised (`configure_settlement`). Nothing here adjusts amounts.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Invalid
from app.ingest import settle
from app.models.account import Account
from app.models.ledger import CardStatement, Transaction
from app.services.ownership import get_owned

_UNSET: Any = object()


async def _owned_card(db: AsyncSession, user_id: str, card_id: str) -> Account:
    card = await get_owned(db, Account, user_id, card_id)
    if card.kind != "card":
        raise Invalid("This account is not a card")
    return card


async def statement_view(db: AsyncSession, user_id: str, statement: CardStatement) -> dict[str, Any]:
    """One bill as the API shows it (amounts stay `Decimal`; the schema serializes them)."""
    items = (
        (
            await db.execute(
                select(Transaction.id).where(
                    Transaction.user_id == user_id, Transaction.card_statement_id == statement.id
                )
            )
        )
        .scalars()
        .all()
    )
    return {
        "id": statement.id,
        "card_account_id": statement.card_account_id,
        "bank_transaction_id": statement.bank_transaction_id,
        "card_payment_transaction_id": statement.card_payment_transaction_id,
        "bill_date": statement.bill_date,
        "amount_due": statement.amount_due,
        "items_total": statement.items_total,
        "difference": statement.difference,
        "covered_from": statement.covered_from,
        "covered_to": statement.covered_to,
        "status": statement.status,
        "item_count": len(items),
        "explanation": await settle.explain(db, user_id, statement),
    }


async def list_statements(db: AsyncSession, user_id: str, card_id: str) -> list[dict[str, Any]]:
    card = await _owned_card(db, user_id, card_id)
    statements = (
        (
            await db.execute(
                select(CardStatement)
                .where(CardStatement.user_id == user_id, CardStatement.card_account_id == card.id)
                .order_by(CardStatement.bill_date.desc(), CardStatement.created_at.desc())
            )
        )
        .scalars()
        .all()
    )
    return [await statement_view(db, user_id, s) for s in statements]


async def list_all_statements(
    db: AsyncSession,
    user_id: str,
    *,
    card_id: str | None = None,
    status: str | None = None,
    limit: int,
    offset: int,
) -> tuple[list[dict[str, Any]], int]:
    """Bills of every card (or one), newest first (bill date, then id), with the card's name and
    currency, and the total. `status` is `matched`, `mismatch` or `manual`."""
    where = [CardStatement.user_id == user_id]
    if card_id is not None:
        where.append(CardStatement.card_account_id == (await _owned_card(db, user_id, card_id)).id)
    if status is not None:
        where.append(CardStatement.status == status)
    total = int((await db.execute(select(func.count(CardStatement.id)).where(*where))).scalar_one())
    rows = (
        await db.execute(
            select(CardStatement, Account.name, Account.currency)
            .join(Account, CardStatement.card_account_id == Account.id)
            .where(*where)
            .order_by(CardStatement.bill_date.desc(), CardStatement.id)
            .limit(limit)
            .offset(offset)
        )
    ).all()
    return [
        {**await statement_view(db, user_id, s), "card_name": name, "currency": currency}
        for s, name, currency in rows
    ], total


async def mismatched_statements(db: AsyncSession, user_id: str) -> list[CardStatement]:
    return list(
        (
            await db.execute(
                select(CardStatement)
                .where(CardStatement.user_id == user_id, CardStatement.status == settle.MISMATCH)
                .order_by(CardStatement.bill_date.desc(), CardStatement.id)
            )
        )
        .scalars()
        .all()
    )


async def resolve(
    db: AsyncSession, user_id: str, statement_id: str, *, card_account_id: str | None = None
) -> dict[str, Any]:
    """Accept a mismatched bill (status `manual`), clear an ambiguity flag, or move the bill to
    another card that this bill's bank account pays (`card_account_id`)."""
    statement = await get_owned(db, CardStatement, user_id, statement_id)
    await settle.lock_with_linked(db, [statement.card_account_id])
    bank_row = (
        await db.get(Transaction, statement.bank_transaction_id) if statement.bank_transaction_id else None
    )
    if card_account_id is not None and card_account_id != statement.card_account_id:
        target = await _owned_card(db, user_id, card_account_id)
        if bank_row is None or target.settlement_account_id != bank_row.account_id:
            raise Invalid("That card is not paid from the account this bill was debited from")
        if target.currency != bank_row.currency:
            raise Invalid("That card has another currency than the bill")
        await settle.lock_with_linked(db, [target.id])
        await settle.drop_statement(db, user_id, statement)
        statement = await settle.link_bill(db, user_id, target, bank_row)
        bank_row.needs_review, bank_row.review_reason = False, None
    elif statement.status == settle.MISMATCH:
        await settle.resolve_manually(db, user_id, statement)
    elif bank_row is not None and bank_row.review_reason == settle.AMBIGUOUS:
        bank_row.needs_review, bank_row.review_reason = False, None
    else:
        raise Invalid("This bill has nothing to resolve")
    await db.commit()
    return await statement_view(db, user_id, statement)


async def configure_settlement(
    db: AsyncSession,
    user_id: str,
    card_id: str,
    *,
    settlement_account_id: str | None = _UNSET,
    patterns: list[str] | None = _UNSET,
    counterparty_ibans: list[str] | None = _UNSET,
    bills: bool | None = _UNSET,
) -> Account:
    """Set the bank account that pays a card and how its bill is recognised; arguments left out stay.
    `bills` marks a card whose purchases come from uploaded bills (placeholder rows then keep months
    without a bill from moving net worth). Debits already imported on that account are scanned for
    bills straight away."""
    card = await _owned_card(db, user_id, card_id)
    if settlement_account_id is not _UNSET and settlement_account_id is not None:
        bank = await get_owned(db, Account, user_id, settlement_account_id)
        if bank.kind != "bank":
            raise Invalid("A card can only be paid from a bank account")
        await settle.lock_with_linked(db, [card.id, bank.id])
    else:
        await settle.lock_with_linked(db, [card.id])
    match = dict(card.settlement_match or {})
    if patterns is not _UNSET:
        cleaned = [p.strip().lower() for p in (patterns or []) if p and p.strip()]
        match["patterns"] = cleaned
    if counterparty_ibans is not _UNSET:
        cleaned_ibans = ["".join(i.split()).upper() for i in (counterparty_ibans or []) if i and i.strip()]
        match["counterparty_ibans"] = cleaned_ibans
    if bills is not _UNSET:
        match[settle.BILLS_KEY] = bool(bills)
    match = {k: v for k, v in match.items() if v}
    card.settlement_match = match or None
    if settlement_account_id is not _UNSET:
        card.settlement_account_id = settlement_account_id
    await db.flush()
    await settle.rescan_bank(db, user_id, card)
    await db.commit()
    await db.refresh(card)
    return card
