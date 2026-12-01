"""Card bill detection and linking (plan B.6).

The model in one paragraph. A purchase on a credit card is spending on the day of the purchase,
in its real category. The monthly bill that the bank debits is NOT spending: it is a settlement
transfer between two of the user's own accounts. Both legs are kept as `kind = 'settlement'`
rows (which `stats.counts_in_flow` excludes) so the card's owed balance is exact:

    owed = purchases - payments        (minus the available balance of the card account)

Detection rule (bank side): a booked debit on a bank account that is the `settlement_account_id`
of a card is that card's bill when its counterparty IBAN is in `settlement_match.counterparty_ibans`
or its description, counterparty or merchant contains one of the card's patterns (lower case,
`settlement_match.patterns`; when the card has none, the card connector's
`DEFAULT_SETTLEMENT_PATTERNS`). The first matching card (oldest first) wins; two matching cards
flag the bank row `settlement_ambiguous`.

Payment leg rule (card side): the bill is linked to a real payment credit already on the card
(`kind = 'settlement'`, amount = +bill, dated from 2 days before to 10 days after the bill
date, not linked yet) when there is one. Otherwise a stand-in credit is booked on the card
(`status = 'pending'`, `source = 'derived'`, `external_ref = 'bill:<bank row id>'`) dated on the
bill date, so the owed balance drops on the payment date even before the card CSV is imported.
When the card CSV later brings the real payment row, it replaces the stand-in IN PLACE: the
stand-in row keeps its id and its links and takes the facts of the real row (source, reference,
dates, description); the freshly inserted duplicate is deleted. No double credit. Importing in
either order ends in the same state.

Bill check: a bill covers the oldest not yet covered regular card rows (purchases, refunds, fees,
interest; booked and pending) dated before the bill date, as a prefix of the rows ordered by date.
The bill matches when some prefix sums to exactly the amount due (the largest such prefix is
taken, so a purchase and its refund stay together). Otherwise the bill is `mismatch`, nothing is
assigned and the difference to the closest smaller prefix is recorded; the review queue shows it.
Nothing is ever adjusted silently. Mismatched bills are checked again after every card import and
every new bill, and matched bills are re-verified, so import order does not matter.

Locking: this module writes to the card account when a bank statement is imported and to the bank
account when a card statement is imported. `linked_account_ids` names the accounts to lock too;
the pipeline takes all account locks up front (`pipeline._prepare`).
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors import registry
from app.connectors.base import AccountHint, AccountKind
from app.core import clock
from app.core.money import ZERO
from app.ingest import apply, batches
from app.models.account import Account
from app.models.enums import CardStatementStatus, TransactionKind
from app.models.ledger import CardStatement, Transaction

if TYPE_CHECKING:
    from app.ingest.pipeline import StatementContext

SETTLEMENT = TransactionKind.SETTLEMENT.value
REGULAR = TransactionKind.REGULAR.value
MATCHED = CardStatementStatus.MATCHED.value
MISMATCH = CardStatementStatus.MISMATCH.value
MANUAL = CardStatementStatus.MANUAL.value

DERIVED_SOURCE = "derived"
STAND_IN_PREFIX = "bill:"
PAYMENT_DAYS_BEFORE = 2  # a real payment credit may be dated this many days before the bank debit
PAYMENT_DAYS_AFTER = 10  # ... or this many days after it
BILLS_KEY = "bills"  # in `settlement_match`: the card's history comes from uploaded bills (see `card_gaps`)
REFERENCES_KEY = "references"  # in `settlement_match`: payment references (digits) of the card account
BILL_DATE_SLACK = dt.timedelta(days=2)
AMBIGUOUS = "settlement_ambiguous"
AMOUNT_DIFFERS = "payment_amount_differs"
LIVE = ("booked", "pending")


# --------------------------------------------------------------------------- configuration


def default_patterns(card: Account) -> tuple[str, ...]:
    """The connector family's default bill patterns for this card (empty when it has none)."""
    family = (card.institution or "").strip().lower()
    if not family:
        return ()
    for connector in registry.STATEMENT_CONNECTORS:
        if connector.account_kind == AccountKind.CARD and (connector.institution or "").lower() == family:
            return tuple(getattr(connector, "DEFAULT_SETTLEMENT_PATTERNS", ()))
    return ()


def card_patterns(card: Account) -> list[str]:
    configured = [str(p).strip().lower() for p in (card.settlement_match or {}).get("patterns", []) if p]
    configured = [p for p in configured if p]
    return configured or [p.lower() for p in default_patterns(card)]


def _clean_iban(value: str | None) -> str:
    return "".join((value or "").split()).upper()


def card_ibans(card: Account) -> set[str]:
    raw = (card.settlement_match or {}).get("counterparty_ibans", [])
    return {i for i in (_clean_iban(str(v)) for v in raw) if i}


def uses_bills(card: Account) -> bool:
    """True when the card's purchases come from uploaded bills: months without a bill are then filled
    with placeholder rows (`card_gaps`) and a payment is checked against the known bill totals."""
    return bool((card.settlement_match or {}).get(BILLS_KEY))


def _digits(value: object) -> str:
    return "".join(ch for ch in str(value or "") if ch.isalnum()).upper()


def card_references(card: Account) -> set[str]:
    raw = (card.settlement_match or {}).get(REFERENCES_KEY, [])
    return {r for r in (_digits(v) for v in raw) if r}


def row_reference(row: Transaction) -> str:
    return _digits((row.source_refs or {}).get("creditor_ref"))


def is_bill_of(card: Account, row: Transaction) -> bool:
    """B.6.1: does this bank debit look like the bill of `card`?"""
    iban = _clean_iban(row.counterparty_iban)
    if iban and iban in card_ibans(card):
        return True
    ref = row_reference(row)
    if ref and ref in card_references(card):
        return True
    haystack = " ".join(t for t in (row.description, row.counterparty_name, row.merchant_raw) if t).lower()
    return any(p in haystack for p in card_patterns(card))


# --------------------------------------------------------------------------- locking


async def linked_account_ids(db: AsyncSession, account_ids: Iterable[str]) -> set[str]:
    """Accounts that a statement import for `account_ids` can also write to: the settlement account
    of a card, and the cards settled from a bank account."""
    ids = sorted(set(account_ids))
    if not ids:
        return set()
    rows = (
        await db.execute(
            select(Account.id, Account.settlement_account_id).where(
                or_(Account.id.in_(ids), Account.settlement_account_id.in_(ids))
            )
        )
    ).all()
    linked: set[str] = set()
    for account_id, settlement_id in rows:
        if settlement_id is None:
            continue
        linked.update((account_id, settlement_id))
    return linked - set(ids)


async def lock_with_linked(db: AsyncSession, account_ids: Iterable[str]) -> None:
    """Take the advisory locks of these accounts and their linked ones, in sorted order."""
    ids = set(account_ids)
    for account_id in sorted(ids | await linked_account_ids(db, ids)):
        await batches.lock_account(db, account_id)


# --------------------------------------------------------------------------- loading


async def _cards_settled_by(db: AsyncSession, user_id: str, bank_id: str) -> list[Account]:
    return list(
        (
            await db.execute(
                select(Account)
                .where(
                    Account.user_id == user_id,
                    Account.kind == "card",
                    Account.settlement_account_id == bank_id,
                    Account.archived_at.is_(None),
                )
                .order_by(Account.created_at, Account.id)
            )
        )
        .scalars()
        .all()
    )


async def _statement_for_bank_row(db: AsyncSession, bank_row_id: str) -> CardStatement | None:
    return (
        await db.execute(select(CardStatement).where(CardStatement.bank_transaction_id == bank_row_id))
    ).scalar_one_or_none()


async def _live_statements(db: AsyncSession, user_id: str, card_id: str) -> list[CardStatement]:
    return list(
        (
            await db.execute(
                select(CardStatement)
                .where(CardStatement.user_id == user_id, CardStatement.card_account_id == card_id)
                .order_by(CardStatement.bill_date, CardStatement.created_at, CardStatement.id)
            )
        )
        .scalars()
        .all()
    )


async def _uncovered_items(
    db: AsyncSession, user_id: str, card_id: str, before: dt.date
) -> list[Transaction]:
    """Regular, live card rows not yet assigned to a bill and dated before `before`, oldest first."""
    return list(
        (
            await db.execute(
                select(Transaction)
                .where(
                    Transaction.user_id == user_id,
                    Transaction.account_id == card_id,
                    Transaction.kind == REGULAR,
                    Transaction.status.in_(LIVE),
                    Transaction.card_statement_id.is_(None),
                    Transaction.date < before,
                )
                .order_by(Transaction.date, Transaction.booking_date.asc().nulls_last(), Transaction.id)
            )
        )
        .scalars()
        .all()
    )


async def _assigned_items(db: AsyncSession, user_id: str, statement_id: str) -> list[Transaction]:
    return list(
        (
            await db.execute(
                select(Transaction).where(
                    Transaction.user_id == user_id, Transaction.card_statement_id == statement_id
                )
            )
        )
        .scalars()
        .all()
    )


# --------------------------------------------------------------------------- the bill check


@dataclass(frozen=True, slots=True)
class Coverage:
    """Result of walking the prefix sums of the uncovered rows against one amount due."""

    matched_count: int  # items 1..k cover the bill exactly; 0 when no prefix does
    closest_count: int  # prefix with the largest sum not above the amount due
    closest_total: Decimal
    all_total: Decimal
    item_count: int


def walk_prefix_sums(amounts: Sequence[Decimal], due: Decimal) -> Coverage:
    """B.6.5. `amounts` are the signed card amounts in order; the sums run over `-amount`."""
    total = ZERO
    matched = 0
    closest_count, closest_total = 0, ZERO
    for count, amount in enumerate(amounts, start=1):
        total += -amount
        if total == due:
            matched = count  # the largest k wins: a purchase and its refund stay together
        if total <= due and total >= closest_total:
            closest_count, closest_total = count, total
    return Coverage(matched, closest_count, closest_total, total, len(amounts))


def _assign(statement: CardStatement, items: Sequence[Transaction]) -> None:
    for item in items:
        item.card_statement_id = statement.id
    statement.covered_from = min((i.date for i in items), default=None)
    statement.covered_to = max((i.date for i in items), default=None)


async def _unassign(db: AsyncSession, user_id: str, statement: CardStatement) -> None:
    for item in await _assigned_items(db, user_id, statement.id):
        item.card_statement_id = None
    statement.covered_from = statement.covered_to = None


async def assess(db: AsyncSession, user_id: str, statement: CardStatement) -> None:
    """Match one bill against the uncovered rows of its card, or record why it does not match."""
    items = await _uncovered_items(db, user_id, statement.card_account_id, statement.bill_date)
    cover = walk_prefix_sums([i.amount for i in items], statement.amount_due)
    if cover.matched_count and statement.amount_due > ZERO:
        _assign(statement, items[: cover.matched_count])
        statement.status = MATCHED
        statement.items_total = statement.amount_due
        statement.difference = ZERO
        return
    statement.status = MISMATCH
    statement.items_total = cover.closest_total
    statement.difference = statement.amount_due - cover.closest_total
    statement.covered_from = statement.covered_to = None


async def refresh_card(db: AsyncSession, user_id: str, card_id: str) -> None:
    """Re-verify the matched bills of a card and check every mismatched one again, oldest first.
    A card whose history comes from uploaded bills is checked against the known bill totals instead
    and its placeholder rows are brought up to date."""
    statements = await _live_statements(db, user_id, card_id)
    card = await db.get(Account, card_id)
    if card is not None and uses_bills(card):
        from app.ingest import card_gaps  # card_gaps reads this module's constants

        totals = await card_gaps.known_bill_totals(db, card_id)
        for statement in statements:
            _assess_by_bills(statement, totals)
        await db.flush()
        await card_gaps.recompute(db, user_id, card)
        return
    for statement in statements:
        if statement.status != MATCHED:
            continue
        items = [
            i
            for i in await _assigned_items(db, user_id, statement.id)
            if i.status in LIVE and i.kind == REGULAR
        ]
        if sum((-i.amount for i in items), ZERO) != statement.amount_due:
            await _unassign(db, user_id, statement)
            statement.status = MISMATCH
    await db.flush()
    for statement in statements:
        if statement.status == MISMATCH:
            await assess(db, user_id, statement)
            await db.flush()


def _assess_by_bills(statement: CardStatement, totals: Sequence[tuple[dt.date, Decimal]]) -> None:
    """A payment of a bills card: `matched` when it pays a bill total the uploaded bills show (the
    closing balance of a bill, or the previous total the next one prints), else `manual`: nothing
    to compare it with (a part payment, or the bill was not uploaded), which is no mismatch."""
    _unassign_sync(statement)
    known = any(
        amount == statement.amount_due and day <= statement.bill_date + BILL_DATE_SLACK
        for day, amount in totals
    )
    statement.status = MATCHED if known else MANUAL
    statement.items_total = statement.amount_due if known else None
    statement.difference = ZERO if known else None


def _unassign_sync(statement: CardStatement) -> None:
    statement.covered_from = statement.covered_to = None


async def explain(db: AsyncSession, user_id: str, statement: CardStatement) -> dict[str, Any]:
    """The likely cause of a mismatched bill (B.6.5), for the review queue and the cards API."""
    if statement.status != MISMATCH:
        return {}
    items = await _uncovered_items(db, user_id, statement.card_account_id, statement.bill_date)
    cover = walk_prefix_sums([i.amount for i in items], statement.amount_due)
    last = max((i.date for i in items), default=None)
    if not items:
        cause = "card_items_missing"
    elif cover.all_total < statement.amount_due:
        cause = "card_csv_incomplete"
    else:
        cause = "partial_payment_or_extra_items"
    return {
        "cause": cause,
        "last_item_date": last.isoformat() if last else None,
        "uncovered_items": cover.item_count,
        "uncovered_total": str(cover.all_total),
    }


# --------------------------------------------------------------------------- payment leg


def _is_stand_in(row: Transaction) -> bool:
    return row.source == DERIVED_SOURCE and (row.external_ref or "").startswith(STAND_IN_PREFIX)


def _clear_category(row: Transaction) -> None:
    row.category_id = None
    row.category_source = None
    row.category_confidence = None


async def _find_real_credit(
    db: AsyncSession, user_id: str, card_id: str, bill_date: dt.date, due: Decimal
) -> Transaction | None:
    rows = (
        (
            await db.execute(
                select(Transaction).where(
                    Transaction.user_id == user_id,
                    Transaction.account_id == card_id,
                    Transaction.kind == SETTLEMENT,
                    Transaction.status == "booked",
                    Transaction.amount == due,
                    Transaction.transfer_peer_id.is_(None),
                    Transaction.source != DERIVED_SOURCE,
                    Transaction.date >= bill_date - dt.timedelta(days=PAYMENT_DAYS_BEFORE),
                    Transaction.date <= bill_date + dt.timedelta(days=PAYMENT_DAYS_AFTER),
                )
            )
        )
        .scalars()
        .all()
    )
    ranked = sorted(rows, key=lambda r: (abs((r.date - bill_date).days), r.date, r.id))
    return ranked[0] if ranked else None


async def _stand_in(
    db: AsyncSession, user_id: str, card: Account, bank_row: Transaction, bill_date: dt.date, due: Decimal
) -> Transaction:
    """The derived card-side payment credit for a bill (revived when an earlier one was voided)."""
    ref = f"{STAND_IN_PREFIX}{bank_row.id}"
    row = (
        await db.execute(
            select(Transaction).where(
                Transaction.user_id == user_id,
                Transaction.account_id == card.id,
                Transaction.source == DERIVED_SOURCE,
                Transaction.external_ref == ref,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        row = Transaction(
            user_id=user_id,
            account_id=card.id,
            source=DERIVED_SOURCE,
            external_ref=ref,
            currency=card.currency,
            merchant="Card bill payment",
            description=f"Card bill payment of {bill_date.isoformat()}",
        )
        db.add(row)
    row.status, row.kind = "pending", SETTLEMENT
    row.date, row.booking_date = bill_date, None
    row.amount = due
    row.void_reason = None
    row.pending_expires_at = None  # a derived credit never expires: the real payment replaces it
    _clear_category(row)
    await db.flush()
    return row


async def _payment_leg(
    db: AsyncSession, user_id: str, card: Account, bank_row: Transaction, bill_date: dt.date, due: Decimal
) -> Transaction:
    real = await _find_real_credit(db, user_id, card.id, bill_date, due)
    if real is not None:
        _clear_category(real)
        return real
    return await _stand_in(db, user_id, card, bank_row, bill_date, due)


async def link_bill(
    db: AsyncSession, user_id: str, card: Account, bank_row: Transaction, *, ambiguous: bool = False
) -> CardStatement:
    """B.6.2 to B.6.5 for one bank debit that is the bill of `card`. Idempotent per bank row."""
    existing = await _statement_for_bank_row(db, bank_row.id)
    if existing is not None:
        return existing
    bank_row.kind = SETTLEMENT
    _clear_category(bank_row)
    if ambiguous:
        bank_row.needs_review, bank_row.review_reason = True, AMBIGUOUS
    bill_date = bank_row.booking_date or bank_row.date
    due = -bank_row.amount
    statement = CardStatement(
        user_id=user_id,
        card_account_id=card.id,
        bank_transaction_id=bank_row.id,
        bill_date=bill_date,
        amount_due=due,
        status=MISMATCH,
    )
    db.add(statement)
    await db.flush()
    leg = await _payment_leg(db, user_id, card, bank_row, bill_date, due)
    statement.card_payment_transaction_id = leg.id
    leg.transfer_peer_id = bank_row.id
    await db.flush()
    bank_row.transfer_peer_id = leg.id
    await db.flush()
    await refresh_card(db, user_id, card.id)
    return statement


async def drop_statement(db: AsyncSession, user_id: str, statement: CardStatement) -> None:
    """Undo a bill link (its bank row was voided): a stand-in is voided, a real credit is unlinked,
    the covered rows are released and the bill row is deleted."""
    card_id = statement.card_account_id
    leg = (
        await db.get(Transaction, statement.card_payment_transaction_id)
        if statement.card_payment_transaction_id
        else None
    )
    bank_row = (
        await db.get(Transaction, statement.bank_transaction_id) if statement.bank_transaction_id else None
    )
    await _unassign(db, user_id, statement)
    await db.delete(statement)
    await db.flush()
    if leg is not None:
        leg.transfer_peer_id = None
        if _is_stand_in(leg):
            leg.status, leg.void_reason = "void", "bill_removed"
    if bank_row is not None:
        bank_row.transfer_peer_id = None
    await db.flush()
    await refresh_card(db, user_id, card_id)


# --------------------------------------------------------------------------- bank side


async def detect_bank_rows(
    db: AsyncSession, user_id: str, bank_id: str, rows: Iterable[Transaction]
) -> list[CardStatement]:
    """B.6.1 to B.6.5 for the booked debits among `rows` on bank account `bank_id`."""
    cards = await _cards_settled_by(db, user_id, bank_id)
    if not cards:
        return []
    out: list[CardStatement] = []
    for row in sorted(rows, key=lambda r: (r.date, r.id)):
        eligible = (
            row.user_id == user_id
            and row.account_id == bank_id
            and row.status == "booked"
            and row.amount < 0
            and row.kind in (REGULAR, SETTLEMENT)
        )
        if not eligible:
            continue
        hits = [c for c in cards if c.currency == row.currency and is_bill_of(c, row)]
        ref = row_reference(row)
        if len(hits) > 1 and ref:
            # two cards of one issuer share the creditor IBAN: the payment reference names the card
            named = [c for c in hits if ref in card_references(c)]
            hits = named or hits
        if not hits:
            continue
        out.append(await link_bill(db, user_id, hits[0], row, ambiguous=len(hits) > 1))
    return out


async def rescan_bank(db: AsyncSession, user_id: str, card: Account) -> int:
    """Detect bills among the already imported debits of the card's settlement account (after the
    account or the patterns were configured). Returns how many bills were linked."""
    if card.settlement_account_id is None:
        return 0
    linked = select(CardStatement.bank_transaction_id).where(CardStatement.bank_transaction_id.is_not(None))
    rows = (
        (
            await db.execute(
                select(Transaction).where(
                    Transaction.user_id == user_id,
                    Transaction.account_id == card.settlement_account_id,
                    Transaction.status == "booked",
                    Transaction.amount < 0,
                    Transaction.kind.in_((REGULAR, SETTLEMENT)),
                    Transaction.id.not_in(linked),
                )
            )
        )
        .scalars()
        .all()
    )
    return len(await detect_bank_rows(db, user_id, card.settlement_account_id, rows))


# --------------------------------------------------------------------------- card side


async def _stand_ins_near(db: AsyncSession, user_id: str, card_id: str, day: dt.date) -> list[Transaction]:
    """Unreplaced stand-ins whose bill date could belong to a real payment credit dated `day`."""
    rows = (
        (
            await db.execute(
                select(Transaction).where(
                    Transaction.user_id == user_id,
                    Transaction.account_id == card_id,
                    Transaction.kind == SETTLEMENT,
                    Transaction.status == "pending",
                    Transaction.source == DERIVED_SOURCE,
                    Transaction.external_ref.like(f"{STAND_IN_PREFIX}%"),
                    Transaction.date >= day - dt.timedelta(days=PAYMENT_DAYS_AFTER),
                    Transaction.date <= day + dt.timedelta(days=PAYMENT_DAYS_BEFORE),
                )
            )
        )
        .scalars()
        .all()
    )
    return sorted(rows, key=lambda r: (abs((day - r.date).days), r.created_at, r.id))


async def _replace_stand_in(
    db: AsyncSession,
    stand_in: Transaction,
    real: Transaction,
    ctx: StatementContext | None,
) -> Transaction:
    """The real payment row takes over the stand-in row, which keeps its id and links."""
    facts = apply.row_facts(real)
    previous = apply._snapshot(stand_in)
    taken = {
        "date": real.date,
        "merchant": real.merchant,
        "source": real.source,
        "import_batch_id": real.import_batch_id,
    }
    await db.delete(real)  # frees the reference before the stand-in takes it (unique indexes)
    await db.flush()
    facts["kind"] = None
    apply.apply_facts(stand_in, facts)
    for name, value in taken.items():
        setattr(stand_in, name, value)
    stand_in.pending_expires_at = None
    stand_in.void_reason = None
    _clear_category(stand_in)
    stand_in.merge_log = [
        *stand_in.merge_log,
        {
            "at": clock.utcnow().isoformat(),
            "batch_id": taken["import_batch_id"],
            "action": "stand_in_replaced",
            "previous": previous,
            "applied": facts,
        },
    ]
    await db.flush()
    if ctx is not None:
        if real in ctx.inserted:
            ctx.inserted.remove(real)
        if stand_in not in ctx.merged:
            ctx.merged.append(stand_in)
    return stand_in


async def _absorb_payment(
    db: AsyncSession, user_id: str, card: Account, row: Transaction, ctx: StatementContext
) -> None:
    """A payment credit that a card import brought: replace the stand-in of the same bill."""
    _clear_category(row)
    if row.transfer_peer_id is not None:
        # Merged into the stand-in by the ordinary pending match: the credit is dated like the real
        # row, so both import orders end in the same state.
        row.date = row.booking_date or row.date
        return
    nearby = await _stand_ins_near(db, user_id, card.id, row.date)
    equal = [s for s in nearby if s.amount == row.amount]
    if equal:
        await _replace_stand_in(db, equal[0], row, ctx)
    elif nearby:
        row.needs_review, row.review_reason = True, AMOUNT_DIFFERS


async def after_card_import(db: AsyncSession, user_id: str, card: Account, ctx: StatementContext) -> None:
    for row in [r for r in (*ctx.inserted, *ctx.merged) if r.user_id == user_id]:
        if row.kind == SETTLEMENT and row.amount > 0 and row.status == "booked":
            await _absorb_payment(db, user_id, card, row, ctx)
    await refresh_card(db, user_id, card.id)


# --------------------------------------------------------------------------- pipeline hook


async def ensure_opening(db: AsyncSession, card: Account) -> None:
    """A bills card with a settlement account starts at zero the day that account's history starts,
    unless the owner set an opening balance. (A statement-derived anchor is replaced: it would hide
    the spending before the first bill instead of showing it as a placeholder.)"""
    if not uses_bills(card) or card.settlement_account_id is None:
        return
    if card.opening_balance is not None and card.opening_balance_source == "manual":
        return
    bank = await db.get(Account, card.settlement_account_id)
    if bank is not None and bank.opening_balance_date is not None:
        card.opening_balance, card.opening_balance_date = ZERO, bank.opening_balance_date
        card.opening_balance_source = "manual"


async def adopt_settlement_account(
    db: AsyncSession, user_id: str, bank: Account, rows: Iterable[Transaction]
) -> None:
    """Bank debits arrived that pay the IBAN of a bills card which has no settlement account yet (its
    bills were uploaded first): that bank account becomes its settlement account."""
    paid = {_clean_iban(r.counterparty_iban) for r in rows if r.amount < 0 and r.counterparty_iban}
    if not paid:
        return
    cards = (
        (
            await db.execute(
                select(Account).where(
                    Account.user_id == user_id,
                    Account.kind == "card",
                    Account.settlement_account_id.is_(None),
                    Account.currency == bank.currency,
                    Account.archived_at.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    for card in cards:
        if uses_bills(card) and card_ibans(card) & paid:
            await lock_with_linked(db, [card.id, bank.id])
            card.settlement_account_id = bank.id
            await ensure_opening(db, card)
    await db.flush()


async def adopt_bill_identity(db: AsyncSession, user_id: str, card: Account, hint: AccountHint) -> None:
    """A bill was uploaded for `card`: remember where its bills are paid (the payee IBAN and the card
    account's payment reference), mark it as a bills card, and pair the bank debits that already
    exist. Nothing is configured that the owner set: a settlement account stays, an opening balance
    stays. Without a settlement account the one bank account that paid this IBAN becomes it, and a
    card without an opening balance starts at zero the day that bank account's history starts, so
    that creating and pairing the card cannot move net worth (the placeholder rows of `card_gaps`
    stand for the spending the bills do not show)."""
    match = dict(card.settlement_match or {})
    ibans = list(match.get("counterparty_ibans", []))
    if hint.settlement_iban and _clean_iban(hint.settlement_iban) not in {_clean_iban(i) for i in ibans}:
        ibans.append(_clean_iban(hint.settlement_iban))
    refs = list(match.get(REFERENCES_KEY, []))
    if hint.settlement_reference and _digits(hint.settlement_reference) not in {_digits(r) for r in refs}:
        refs.append(_digits(hint.settlement_reference))
    match.update({"counterparty_ibans": ibans, REFERENCES_KEY: refs, BILLS_KEY: True})
    card.settlement_match = {k: v for k, v in match.items() if v}
    if card.settlement_account_id is None and ibans:
        banks = (
            (
                await db.execute(
                    select(Account)
                    .join(Transaction, Transaction.account_id == Account.id)
                    .where(
                        Account.user_id == user_id,
                        Account.kind == "bank",
                        Account.currency == card.currency,
                        Account.archived_at.is_(None),
                        Transaction.counterparty_iban.in_(ibans),
                    )
                    .distinct()
                )
            )
            .scalars()
            .all()
        )
        if len(banks) == 1:
            await lock_with_linked(db, [card.id, banks[0].id])
            card.settlement_account_id = banks[0].id
    await ensure_opening(db, card)
    await db.flush()
    await rescan_bank(db, user_id, card)


async def run(ctx: StatementContext) -> None:
    """Registered in `pipeline.AFTER_APPLY`: runs after the lines are written and categorized."""
    account = ctx.account
    if account.kind == "bank":
        rows = [r for r in (*ctx.inserted, *ctx.merged) if r.user_id == ctx.user_id]
        await adopt_settlement_account(ctx.db, ctx.user_id, account, rows)
        bills = await detect_bank_rows(ctx.db, ctx.user_id, account.id, rows)
        ctx.bills_linked = len(bills)
        ctx.bills_mismatched = sum(1 for b in bills if b.status == MISMATCH)
    elif account.kind == "card":
        if ctx.connector.code == "viseca_pdf":
            await adopt_bill_identity(ctx.db, ctx.user_id, account, ctx.statement.account)
        await after_card_import(ctx.db, ctx.user_id, account, ctx)


# --------------------------------------------------------------------------- row state changes


async def on_voided(db: AsyncSession, user_id: str, row: Transaction) -> None:
    """A row was voided (deleted by the user): keep bills, legs and coverage consistent."""
    account = await db.get(Account, row.account_id)
    if account is None:
        return
    await lock_with_linked(db, [account.id])
    statement = await _statement_for_bank_row(db, row.id)
    if statement is not None:
        await drop_statement(db, user_id, statement)
        return
    if account.kind != "card":
        return
    if row.kind == SETTLEMENT:
        leg_of = (
            await db.execute(select(CardStatement).where(CardStatement.card_payment_transaction_id == row.id))
        ).scalar_one_or_none()
        if leg_of is not None and leg_of.bank_transaction_id is not None:
            bank_row = await db.get(Transaction, leg_of.bank_transaction_id)
            row.transfer_peer_id = None
            if bank_row is not None and bank_row.status != "void":
                leg = await _payment_leg(db, user_id, account, bank_row, leg_of.bill_date, leg_of.amount_due)
                leg_of.card_payment_transaction_id = leg.id
                leg.transfer_peer_id = bank_row.id
                bank_row.transfer_peer_id = leg.id
    await refresh_card(db, user_id, account.id)


async def on_restored(db: AsyncSession, user_id: str, row: Transaction) -> None:
    """A voided row came back: re-link a bill, adopt a payment credit, re-verify the coverage."""
    account = await db.get(Account, row.account_id)
    if account is None:
        return
    await lock_with_linked(db, [account.id])
    if account.kind == "bank":
        await detect_bank_rows(db, user_id, account.id, [row])
        return
    if account.kind != "card":
        return
    if row.kind == SETTLEMENT and row.amount > 0 and row.status == "booked" and row.transfer_peer_id is None:
        for stand_in in await _stand_ins_near(db, user_id, account.id, row.date):
            if stand_in.amount != row.amount:
                continue
            statement = (
                await db.execute(
                    select(CardStatement).where(CardStatement.card_payment_transaction_id == stand_in.id)
                )
            ).scalar_one_or_none()
            if statement is None:
                continue
            stand_in.status, stand_in.void_reason, stand_in.transfer_peer_id = "void", "replaced", None
            await db.flush()
            statement.card_payment_transaction_id = row.id
            row.transfer_peer_id = statement.bank_transaction_id
            if statement.bank_transaction_id is not None:
                bank_row = await db.get(Transaction, statement.bank_transaction_id)
                if bank_row is not None:
                    bank_row.transfer_peer_id = row.id
            break
    await refresh_card(db, user_id, account.id)


# --------------------------------------------------------------------------- manual resolution


async def resolve_manually(db: AsyncSession, user_id: str, statement: CardStatement) -> None:
    """The owner accepts a mismatched bill: the closest smaller prefix of rows is assigned to it (so
    later bills start after it) and the recorded difference stays."""
    items = await _uncovered_items(db, user_id, statement.card_account_id, statement.bill_date)
    cover = walk_prefix_sums([i.amount for i in items], statement.amount_due)
    _assign(statement, items[: cover.closest_count])
    statement.status = MANUAL
    statement.items_total = cover.closest_total
    statement.difference = statement.amount_due - cover.closest_total
    bank_row = (
        await db.get(Transaction, statement.bank_transaction_id) if statement.bank_transaction_id else None
    )
    if bank_row is not None and bank_row.review_reason == AMBIGUOUS:
        bank_row.needs_review, bank_row.review_reason = False, None
    await db.flush()
    await refresh_card(db, user_id, statement.card_account_id)


__all__ = [
    "Coverage",
    "assess",
    "detect_bank_rows",
    "explain",
    "is_bill_of",
    "link_bill",
    "linked_account_ids",
    "refresh_card",
    "rescan_bank",
    "run",
    "walk_prefix_sums",
]
