"""The user's own investment and pension accounts, and the bank transfers that feed them.

`link_account` makes (or finds) a broker account for a counterparty IBAN, adds one rule keyed on
that IBAN ("counterparty IBAN equals X" sets the kind `transfer`, category Transfer when there is
one), and marks the lines already imported the same way. Money sent there is then a transfer: it
is not spending, and the bank balance still drops, so net worth moves only when the value of the
account (its positions) arrives. Nothing here commits; it is safe to repeat.
"""

from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Invalid
from app.models.account import Account
from app.models.categorization import CategorizationRule, Category
from app.models.enums import MatchField, MatchType, TransactionKind
from app.models.ledger import Transaction
from app.services import rules
from app.services.user_time import get_base_currency

LINKABLE_KINDS = frozenset({"broker"})
RULE_PRIORITY = 20  # before the generic rules: an own account's IBAN is the most specific fact


@dataclass(frozen=True, slots=True)
class LinkResult:
    account_id: str
    created: bool
    rule_id: str
    lines_marked: int


def clean_iban(raw: str) -> str:
    iban = "".join(raw.split()).upper()
    if not (15 <= len(iban) <= 34 and iban[:2].isalpha() and iban[2:4].isdigit() and iban.isalnum()):
        raise Invalid("That is not an IBAN")
    return iban


async def link_account(
    db: AsyncSession,
    user_id: str,
    *,
    name: str,
    kind: str,
    iban: str,
    currency: str | None = None,
    institution: str | None = None,
) -> LinkResult:
    if kind not in LINKABLE_KINDS:
        raise Invalid("Own investment accounts are broker accounts")
    iban = clean_iban(iban)
    account = (
        await db.execute(select(Account).where(Account.user_id == user_id, Account.name == name))
    ).scalar_one_or_none()
    created = account is None
    if account is None:
        account = Account(
            user_id=user_id,
            name=name,
            kind=kind,
            currency=currency or await get_base_currency(db, user_id),
            iban=iban,
            institution=institution,
        )
        db.add(account)
        await db.flush()
    elif account.kind != kind or account.iban not in (None, iban):
        raise Invalid(f"{name} exists and is a different account")
    elif account.iban is None:
        account.iban = iban

    category_id = (
        await db.execute(
            select(Category.id).where(Category.user_id == user_id, Category.name == "Transfer").limit(1)
        )
    ).scalar_one_or_none()
    rule = (
        await db.execute(
            select(CategorizationRule).where(
                CategorizationRule.user_id == user_id,
                CategorizationRule.match_field == MatchField.COUNTERPARTY_IBAN.value,
                CategorizationRule.match_type == MatchType.EQUALS.value,
                func.upper(CategorizationRule.pattern) == iban,
                CategorizationRule.set_kind == TransactionKind.TRANSFER.value,
            )
        )
    ).scalar_one_or_none()
    if rule is None:
        rule = await rules.create_rule(
            db,
            user_id,
            match_field=MatchField.COUNTERPARTY_IBAN.value,
            match_type=MatchType.EQUALS.value,
            pattern=iban,
            category_id=category_id,
            set_kind=TransactionKind.TRANSFER.value,
            priority=RULE_PRIORITY,
        )
    marked = await _mark_existing(db, user_id, iban, category_id)
    return LinkResult(account.id, created, rule.id, marked)


async def _mark_existing(db: AsyncSession, user_id: str, iban: str, category_id: str | None) -> int:
    """Regular, not-deleted lines to this IBAN become transfers; a category someone chose stays."""
    where = (
        Transaction.user_id == user_id,
        func.upper(Transaction.counterparty_iban) == iban,
        Transaction.kind == TransactionKind.REGULAR.value,
        Transaction.status != "void",
    )
    ids = list((await db.execute(select(Transaction.id).where(*where))).scalars())
    if not ids:
        return 0
    await db.execute(
        update(Transaction).where(Transaction.id.in_(ids)).values(kind=TransactionKind.TRANSFER.value)
    )
    if category_id is not None:
        await db.execute(
            update(Transaction)
            .where(Transaction.id.in_(ids), Transaction.category_id.is_(None))
            .values(category_id=category_id, category_source="rule", category_confidence=Decimal(1))
        )
    return len(ids)


async def paid_in(db: AsyncSession, user_id: str, iban: str) -> Decimal:
    """Money sent to this IBAN from the user's accounts (a positive total), not counting deleted lines."""
    total = (
        await db.execute(
            select(func.coalesce(func.sum(-Transaction.amount), 0)).where(
                Transaction.user_id == user_id,
                func.upper(Transaction.counterparty_iban) == clean_iban(iban),
                Transaction.kind == TransactionKind.TRANSFER.value,
                Transaction.status != "void",
                Transaction.amount < 0,
            )
        )
    ).scalar_one()
    return Decimal(total)
