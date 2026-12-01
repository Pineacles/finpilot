"""Which account does a statement belong to (plan C.3 step 3, first function).

Order: an explicit account id (ownership-checked, 404 for a foreign or unknown id), then the
statement's IBAN, then its card number, then its account label, then the single account of the
connector's kind. Every lookup is scoped to the calling user, so an IBAN that belongs to another
user's account is simply unknown here and creates a new account for the caller.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors.base import AccountHint, StatementConnector
from app.core.errors import Invalid, Unprocessable
from app.core.money import default_currency
from app.core.sql import LIKE_ESCAPE, escape_like
from app.models.account import Account
from app.models.enums import AccountKind
from app.services.ownership import get_owned

NAME_MAX = 100
_DEFAULT_NAMES = {
    "viseca": "Viseca Card",
    "valiant": "Valiant Bank",
    "postfinance": "PostFinance",
}


def routing_key(hint: AccountHint) -> str:
    """The identifier a concurrent import would also route by (for the find-or-create lock)."""
    return hint.iban or (f"card:{hint.card_last4}" if hint.card_last4 else "") or f"kind:{hint.kind.value}"


async def find_account(
    db: AsyncSession, user_id: str, hint: AccountHint, explicit_id: str | None
) -> Account | None:
    """The caller's account for this statement, or None when a new one has to be created."""
    if explicit_id:
        return await get_owned(db, Account, user_id, explicit_id)
    mine = Account.user_id == user_id
    if hint.iban:
        found = (
            await db.execute(select(Account).where(mine, Account.iban == hint.iban))
        ).scalar_one_or_none()
        return found
    if hint.card_last4:
        found = (
            await db.execute(select(Account).where(mine, Account.card_last4 == hint.card_last4))
        ).scalar_one_or_none()
        return found
    if hint.label:
        labelled = list(
            (await db.execute(select(Account).where(mine, Account.external_label == hint.label[:64])))
            .scalars()
            .all()
        )
        if len(labelled) > 1:
            raise Invalid(
                f"{len(labelled)} accounts share the label this file names. Choose the account and import again."
            )
        if labelled:
            return labelled[0]
    candidates = list(
        (
            await db.execute(
                select(Account)
                .where(mine, Account.kind == hint.kind.value, Account.archived_at.is_(None))
                .order_by(Account.created_at, Account.id)
            )
        )
        .scalars()
        .all()
    )
    if len(candidates) > 1:
        raise Invalid(
            f"You have {len(candidates)} {hint.kind.value} accounts and this file does not say which one it "
            "belongs to. Choose the account and import again."
        )
    return candidates[0] if candidates else None


async def _free_name(db: AsyncSession, user_id: str, base: str) -> str:
    base = base[:NAME_MAX]
    taken = set(
        (
            await db.execute(
                select(Account.name).where(
                    Account.user_id == user_id, Account.name.like(f"{escape_like(base)}%", escape=LIKE_ESCAPE)
                )
            )
        )
        .scalars()
        .all()
    )
    if base not in taken:
        return base
    n = 2
    while f"{base} {n}"[:NAME_MAX] in taken:
        n += 1
    return f"{base} {n}"[:NAME_MAX]


def _account_name(hint: AccountHint, connector: StatementConnector) -> str:
    if hint.name:
        return hint.name
    family = (connector.institution or hint.institution or "").strip()
    if hint.iban:
        return f"{family or 'Bank'} {hint.iban[-4:]}"
    if hint.card_last4:
        return f"{family or 'Card'} card {hint.card_last4}"
    return _DEFAULT_NAMES.get(
        family.lower(), "Imported account" if hint.kind == AccountKind.BANK else "Imported card"
    )


async def create_account(
    db: AsyncSession,
    user_id: str,
    base_currency: str | None,
    hint: AccountHint,
    connector: StatementConnector,
) -> Account:
    """A new account for the caller, described by the statement."""
    account = Account(
        user_id=user_id,
        name=await _free_name(db, user_id, _account_name(hint, connector)),
        kind=hint.kind.value,
        currency=(hint.currency or base_currency or default_currency()).upper(),
        institution=(connector.institution or "").lower()[:32] or None,
        iban=hint.iban,
        card_last4=hint.card_last4,
        external_label=hint.label[:64] if hint.label else None,
    )
    db.add(account)
    await db.flush()
    return account


def check_explicit_account(account: Account, hint: AccountHint) -> None:
    """A chosen account must agree with the identifiers the statement itself carries (422)."""
    if hint.iban and account.iban and hint.iban != account.iban:
        raise Unprocessable(
            "The statement belongs to a different account (its IBAN does not match the chosen account)"
        )
    if hint.card_last4 and account.card_last4 and hint.card_last4 != account.card_last4:
        raise Unprocessable(
            "The statement belongs to a different card (its card number does not match the chosen account)"
        )
