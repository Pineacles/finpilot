"""Manual transfers between a user's own accounts.

A transfer is two linked rows: money out of one account and the same amount into the other, both
`kind = 'transfer'` and booked, so the ledger shows them, the balances move, and the month summary,
statistics and budgets skip them (only `regular` rows count as spending or income).

- nothing here commits: the caller commits, so the audit row is part of the same transaction;
- only bank and cash accounts take part: card bills are settled from statements and a broker's value
  comes from its positions. Both accounts must be in the same currency (no conversion);
- `Idempotency-Key`: the key's sha256 is stored in the legs' `external_ref`, so a repeated call
  with the same request returns the existing transfer and the same key with another request is
  refused (409). Undo deletes both legs, which frees the key;
- undo is a hard delete of both legs under the account locks: manual legs have no statement
  reference to protect, and the balance chain is refreshed afterwards.
"""

import datetime as dt
import hashlib
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Conflict, Invalid
from app.ingest import reconcile
from app.models.account import Account
from app.models.enums import ActorKind
from app.models.ledger import Transaction
from app.services import audit
from app.services.actor import Actor
from app.services.ownership import NotOwnedError, get_owned

SOURCE = "manual"
KIND = "transfer"
REF_PREFIX = "move:"
ALLOWED_KINDS = frozenset({"bank", "cash"})
NOTES_SOURCE = "user"


@dataclass(frozen=True, slots=True)
class TransferInput:
    from_account_id: str
    to_account_id: str
    amount: Decimal
    date: dt.date
    notes: str | None


@dataclass(frozen=True, slots=True)
class Transfer:
    out_leg: Transaction
    in_leg: Transaction
    created: bool

    @property
    def id(self) -> str:
        return self.out_leg.id


def key_hash(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def _ref(hashed: str, leg: str) -> str:
    return f"{REF_PREFIX}{hashed}:{leg}"


def _same_request(out_leg: Transaction, in_leg: Transaction, body: TransferInput) -> bool:
    return (
        out_leg.account_id == body.from_account_id
        and in_leg.account_id == body.to_account_id
        and in_leg.amount == body.amount
        and out_leg.date == body.date
        and (out_leg.notes or None) == (body.notes or None)
    )


async def _legs(db: AsyncSession, user_id: str, out_id: str) -> tuple[Transaction, Transaction] | None:
    """Both legs of the transfer named by its outgoing leg (None when it is not a manual transfer)."""
    out_leg = (
        await db.execute(
            select(Transaction).where(
                Transaction.id == out_id,
                Transaction.user_id == user_id,
                Transaction.kind == KIND,
                Transaction.source == SOURCE,
                Transaction.amount < 0,
                Transaction.transfer_peer_id.is_not(None),
            )
        )
    ).scalar_one_or_none()
    if out_leg is None or out_leg.transfer_peer_id is None:
        return None
    in_leg = await db.get(Transaction, out_leg.transfer_peer_id)
    if in_leg is None or in_leg.user_id != user_id or in_leg.kind != KIND:
        return None
    return out_leg, in_leg


async def _existing(db: AsyncSession, user_id: str, hashed: str) -> Transfer | None:
    out_leg = (
        await db.execute(
            select(Transaction).where(
                Transaction.user_id == user_id,
                Transaction.source == SOURCE,
                Transaction.external_ref == _ref(hashed, "out"),
            )
        )
    ).scalar_one_or_none()
    if out_leg is None:
        return None
    legs = await _legs(db, user_id, out_leg.id)
    if legs is None:
        return None
    return Transfer(legs[0], legs[1], created=False)


async def _accounts(db: AsyncSession, user_id: str, body: TransferInput) -> tuple[Account, Account]:
    if body.from_account_id == body.to_account_id:
        raise Invalid("Choose two different accounts")
    source = await get_owned(db, Account, user_id, body.from_account_id)
    target = await get_owned(db, Account, user_id, body.to_account_id)
    for account in (source, target):
        if account.archived_at is not None:
            raise Invalid(f"{account.name} is archived")
        if account.kind not in ALLOWED_KINDS:
            raise Invalid(
                f"{account.name} is a {account.kind} account: money can only be moved between "
                "bank and cash accounts"
            )
    if source.currency != target.currency:
        raise Invalid(
            f"{source.name} is in {source.currency} and {target.name} is in {target.currency}: "
            "moving money between currencies is not supported"
        )
    return source, target


def _leg(user_id: str, account: Account, other: Account, body: TransferInput, outgoing: bool) -> Transaction:
    return Transaction(
        user_id=user_id,
        account_id=account.id,
        status="booked",
        kind=KIND,
        date=body.date,
        booking_date=body.date,
        amount=-body.amount if outgoing else body.amount,
        currency=account.currency,
        merchant=f"Transfer to {other.name}" if outgoing else f"Transfer from {other.name}",
        notes=body.notes or None,
        notes_source=NOTES_SOURCE if body.notes else None,
        source=SOURCE,
    )


async def create_transfer(
    db: AsyncSession, user_id: str, body: TransferInput, idempotency_key: str | None = None
) -> Transfer:
    hashed = key_hash(idempotency_key) if idempotency_key else None
    if hashed is not None:
        await db.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"), {"k": f"{user_id}:move:{hashed}"}
        )
        found = await _existing(db, user_id, hashed)
        if found is not None:
            if not _same_request(found.out_leg, found.in_leg, body):
                raise Conflict("This Idempotency-Key was already used for a different request")
            return found
    source, target = await _accounts(db, user_id, body)
    await reconcile.lock_accounts(db, [source.id, target.id])
    out_leg = _leg(user_id, source, target, body, outgoing=True)
    in_leg = _leg(user_id, target, source, body, outgoing=False)
    if hashed is not None:
        out_leg.external_ref, in_leg.external_ref = _ref(hashed, "out"), _ref(hashed, "in")
    db.add_all([out_leg, in_leg])
    await db.flush()
    out_leg.transfer_peer_id, in_leg.transfer_peer_id = in_leg.id, out_leg.id
    await db.flush()
    await reconcile.refresh_accounts(db, user_id, [source.id, target.id])
    await audit.record_for_actor(
        db,
        Actor(kind=ActorKind.USER, user_id=user_id),
        "transfer.create",
        entity_type="transfer",
        entity_id=out_leg.id,
        after=audit.jsonable_dict(
            {
                "from_account_id": source.id,
                "to_account_id": target.id,
                "amount": body.amount,
                "currency": source.currency,
                "date": body.date,
                "notes": body.notes,
                "transaction_ids": [out_leg.id, in_leg.id],
            }
        ),
    )
    return Transfer(out_leg, in_leg, created=True)


async def delete_transfer(db: AsyncSession, user_id: str, transfer_id: str) -> None:
    """Delete both legs of a manual transfer. 404 for an unknown id, another user's, or a row that is
    not a manual transfer (an imported transfer is never deleted here)."""
    legs = await _legs(db, user_id, transfer_id)
    if legs is None:
        raise NotOwnedError("Transfer", transfer_id)
    out_leg, in_leg = legs
    accounts = [out_leg.account_id, in_leg.account_id]
    await reconcile.lock_accounts(db, accounts)
    snapshot = audit.jsonable_dict(
        {
            "from_account_id": out_leg.account_id,
            "to_account_id": in_leg.account_id,
            "amount": in_leg.amount,
            "currency": in_leg.currency,
            "date": out_leg.date,
            "notes": out_leg.notes,
        }
    )
    out_leg.transfer_peer_id = in_leg.transfer_peer_id = None
    await db.flush()
    await db.delete(out_leg)
    await db.delete(in_leg)
    await db.flush()
    await reconcile.refresh_accounts(db, user_id, accounts)
    await audit.record_for_actor(
        db,
        Actor(kind=ActorKind.USER, user_id=user_id),
        "transfer.delete",
        entity_type="transfer",
        entity_id=transfer_id,
        before=snapshot,
    )
