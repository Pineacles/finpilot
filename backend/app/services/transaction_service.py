"""Business logic for transactions and categories.

Shared between the dashboard router (transactions.py) and the agent API
(api/endpoints/agent/) so the two surfaces can't drift out of sync. Routers stay thin:
parse/validate the request, call into this module, shape the response.
"""

import re
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from dateutil.relativedelta import relativedelta
from sqlalchemy import ColumnElement, String, and_, cast, delete, desc, func, not_, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.errors import Conflict, NotFound
from app.core.money import to_decimal
from app.core.sql import LIKE_ESCAPE, escape_like
from app.ingest import reconcile, settle
from app.ingest.expire import DELETED_BY_USER
from app.models.account import Account
from app.models.categorization import Category, Merchant
from app.models.enums import CategoryType
from app.models.ledger import Transaction, TransactionSplit
from app.schemas.finance import (
    ActivityTransactionResponse,
    CategoryUpdate,
    TransactionCreate,
    TransactionResponse,
    TransactionUpdate,
)
from app.services import colors
from app.services.merchant_patterns import set_patterns
from app.services.ownership import NotOwnedError, check_owned, get_owned, get_owned_many
from app.services.stats import (
    SPLIT_JOIN,
    counts_in_flow,
    income_amount,
    is_spending_row,
    line_income,
    spent_between,
)
from app.services.transaction_splits import split_counts


class TransactionNotFoundError(NotFound):
    """Raised when a transaction_id doesn't exist (or isn't owned by the user). A domain error
    (404), so a router that does not catch it still answers correctly."""

    def __init__(self, transaction_id: str):
        self.transaction_id = transaction_id
        super().__init__(f"Transaction not found: {transaction_id}")


# Kinds that move money without earning or spending it.
MONEY_MOVES = ("transfer", "settlement")
_AMOUNT_TEXT = re.compile(r"\d+(\.\d{0,2})?")


@dataclass(frozen=True, slots=True)
class TransactionFilter:
    """Everything a transaction list can be narrowed by. The dashboard and the agent API build the
    same filter and call the same `list_transactions`, so the same filter gives the same rows.

    `counted` keeps only the rows that count as income or spending (`stats.counts_in_flow`: regular
    kind, not void, not in a transfer category) and `direction` splits those into `spending` (money
    out, refunds on cards count negatively) and `income`. They are what the monthly review's totals
    are made of, so a caller can fetch the rows behind a number.
    """

    category_id: str | None = None
    include_children: bool = False  # with `category_id`: also every category below it
    merchant: str | None = None  # the merchant name exactly (not a text search)
    # Only what the spending breakdowns count as spending: counted rows, money out (or a card refund),
    # not filed under an income category. The rows behind a number of the merchants view.
    spending_only: bool = False
    category_name: str | None = None
    account_id: str | None = None
    from_date: date | None = None
    to_date: date | None = None
    search: str | None = None
    status: str | None = None
    kind: str | None = None
    uncategorized: bool = False
    needs_review: bool | None = None
    counted: bool = False
    direction: str | None = None
    include_void: bool = False
    estimated: bool | None = None  # amount_estimated: only estimates (True) or only exact amounts (False)
    category_source: str | None = (
        None  # who set the category: rule, merchant, history, classifier, ai, agent, user
    )
    # True: only transfers and card settlements; False: none of them; None: both.
    transfers: bool | None = None


def _filter_conditions(user_id: str, f: TransactionFilter) -> list[ColumnElement[bool]]:
    conditions: list[ColumnElement[bool]] = [Transaction.user_id == user_id]
    if not f.include_void and f.status != "void":
        conditions.append(Transaction.status != "void")
    if f.status:
        conditions.append(Transaction.status == f.status)
    if f.kind:
        conditions.append(Transaction.kind == f.kind)
    if f.category_id and f.include_children:
        tree = (
            select(Category.id)
            .where(Category.id == f.category_id, Category.user_id == user_id)
            .cte("category_tree", recursive=True)
        )
        tree = tree.union_all(
            select(Category.id).where(Category.parent_id == tree.c.id, Category.user_id == user_id)
        )
        conditions.append(Transaction.category_id.in_(select(tree.c.id)))
    elif f.category_id:
        conditions.append(Transaction.category_id == f.category_id)
    if f.merchant:
        conditions.append(Transaction.merchant == f.merchant)
    if f.spending_only:
        income_categories = select(Category.id).where(Category.type == CategoryType.INCOME.value)
        conditions.append(counts_in_flow())
        conditions.append(is_spending_row())
        conditions.append(
            or_(Transaction.category_id.is_(None), Transaction.category_id.not_in(income_categories))
        )
    if f.transfers is not None:
        moves = Transaction.kind.in_(MONEY_MOVES)
        conditions.append(moves if f.transfers else not_(moves))
    if f.category_name:
        conditions.append(Category.name == f.category_name)
    if f.uncategorized:
        conditions.append(Transaction.category_id.is_(None))
        conditions.append(Transaction.kind != "adjustment")
    if f.account_id:
        conditions.append(Transaction.account_id == f.account_id)
    if f.from_date:
        conditions.append(Transaction.date >= f.from_date)
    if f.to_date:
        conditions.append(Transaction.date <= f.to_date)
    if f.search:
        like = f"%{escape_like(f.search)}%"
        # The cleaned name and what the bank sent: "SWISSCHARGE" finds the line whatever it was renamed to.
        matches = [
            Transaction.merchant.ilike(like, escape=LIKE_ESCAPE),
            Transaction.description.ilike(like, escape=LIKE_ESCAPE),
            Transaction.merchant_raw.ilike(like, escape=LIKE_ESCAPE),
            Transaction.counterparty_name.ilike(like, escape=LIKE_ESCAPE),
            Transaction.notes.ilike(like, escape=LIKE_ESCAPE),
            Category.name.ilike(like, escape=LIKE_ESCAPE),
        ]
        number = f.search.strip().replace(",", ".")
        if _AMOUNT_TEXT.fullmatch(number):  # "12.5" finds a payment of 12.50
            matches.append(cast(func.abs(Transaction.amount), String).like(f"%{number}%"))
        conditions.append(or_(*matches))
    if f.needs_review is not None:
        conditions.append(Transaction.needs_review.is_(f.needs_review))
    if f.estimated is not None:
        conditions.append(Transaction.amount_estimated.is_(f.estimated))
    if f.category_source:
        conditions.append(Transaction.category_source == f.category_source)
    if f.counted or f.direction:
        conditions.append(counts_in_flow())
    if f.direction == "spending":
        conditions.append(is_spending_row())
    elif f.direction == "income":
        conditions.append(income_amount() > 0)
    return conditions


def filter_conditions(user_id: str, f: TransactionFilter) -> list[ColumnElement[bool]]:
    """The WHERE conditions of a filter, always including `user_id`. The data export reads the same
    rows the list shows by calling this."""
    return _filter_conditions(user_id, f)


async def list_transactions(
    db: AsyncSession,
    user_id: str,
    *,
    category_id: str | None = None,
    category_name: str | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    search: str | None = None,
    limit: int = 50,
    offset: int = 0,
    include_void: bool = False,
    flt: TransactionFilter | None = None,
    with_bank_text: bool = False,
) -> list[TransactionResponse]:
    """List transactions for a user, newest first (date, then id, so paging never skips or repeats a
    row). Void rows (expired or contradicted pending rows, soft-deleted rows, kept for audit) are hidden
    unless `include_void`. The keyword filters are the dashboard's; `flt` carries the full filter.

    `category_id` (exact id match) and `category_name` (join on Category.name) are both supported
    since the dashboard surface filters by id and the agent surface by human-readable name.
    """
    f = flt or TransactionFilter(
        category_id=category_id,
        category_name=category_name,
        from_date=from_date,
        to_date=to_date,
        search=search,
        include_void=include_void,
    )
    if f.category_id and f.include_children:
        # a category of someone else (or none at all) is a 404, not an empty list
        await get_owned(db, Category, user_id, f.category_id)
    ParentCat = aliased(Category)
    query = (
        select(Transaction, Category, ParentCat)
        .outerjoin(Category, Transaction.category_id == Category.id)
        .outerjoin(ParentCat, Category.parent_id == ParentCat.id)
        .where(*_filter_conditions(user_id, f))
        .order_by(desc(Transaction.date), desc(Transaction.id))
        .limit(limit)
        .offset(offset)
    )
    result = await db.execute(query)

    return await _with_split_counts(
        db,
        user_id,
        [_response(txn, cat, parent_cat, with_bank_text) for txn, cat, parent_cat in result.all()],
    )


@dataclass(frozen=True, slots=True)
class ListFacets:
    pending: int
    review: int
    transfers: int
    uncategorized: int
    months: list[str]
    month: str | None
    spent: Decimal
    pending_spent: Decimal
    income: Decimal
    transfer_volume: Decimal


async def list_facets(db: AsyncSession, user_id: str, *, month: str | None, today: date) -> ListFacets:
    """What the Activity page shows around its list, over every row and not just the loaded ones:
    the filter chip counts, the months that have rows (newest first) and the month card's figures
    for `month` (default: this month when it has rows, else the newest one). Void rows are left out."""
    moves = Transaction.kind.in_(MONEY_MOVES)
    month_key = func.to_char(Transaction.date, "YYYY-MM")
    live = Transaction.user_id == user_id, Transaction.status != "void"
    counts = (
        await db.execute(
            select(
                # Derived bookkeeping rows (card bill stand-ins) wait for a bank debit that may never
                # come; they are not pending purchases and stay out of this count.
                func.count().filter(Transaction.status == "pending", Transaction.source != "derived"),
                func.count().filter(Transaction.needs_review.is_(True)),
                func.count().filter(moves),
                # An adjustment ("card spending not itemised") is no spending, so it is not uncategorised.
                func.count().filter(
                    not_(moves), Transaction.category_id.is_(None), Transaction.kind != "adjustment"
                ),
            ).where(*live)
        )
    ).one()
    months = [
        r[0]
        for r in (await db.execute(select(month_key).where(*live).distinct().order_by(desc(month_key)))).all()
    ]
    this = today.strftime("%Y-%m")
    chosen = month if month in months else (this if this in months else (months[0] if months else None))
    spent = pending = income = volume = Decimal(0)
    if chosen:
        # The month card's figures use the statistics page's rules (`stats.spent_between`, line income)
        # so Activity and Statistics always agree; transfers are kind-based and only shown beside.
        first = date.fromisoformat(f"{chosen}-01")
        last = (first + relativedelta(months=1)) - timedelta(days=1)
        spent = await spent_between(db, user_id, first, last)
        pending = await spent_between(db, user_id, first, last, pending_only=True)
        income = to_decimal(
            (
                await db.execute(
                    select(func.coalesce(func.sum(line_income()), 0))
                    .select_from(Transaction)
                    .outerjoin(TransactionSplit, SPLIT_JOIN)
                    .where(
                        Transaction.user_id == user_id,
                        counts_in_flow(lines=True),
                        Transaction.date >= first,
                        Transaction.date <= last,
                    )
                )
            ).scalar()
        )
        volume = to_decimal(
            (
                await db.execute(
                    select(func.coalesce(func.sum(func.abs(Transaction.amount)), 0)).where(
                        *live, moves, month_key == chosen
                    )
                )
            ).scalar()
        )
    return ListFacets(
        pending=counts[0],
        review=counts[1],
        transfers=counts[2],
        uncategorized=counts[3],
        months=months,
        month=chosen,
        spent=spent,
        pending_spent=pending,
        income=income,
        transfer_volume=volume,
    )


async def count_transactions(db: AsyncSession, user_id: str, flt: TransactionFilter) -> int:
    """How many rows `list_transactions` would return for this filter without paging."""
    query = (
        select(func.count(Transaction.id))
        .select_from(Transaction)
        .outerjoin(Category, Transaction.category_id == Category.id)
        .where(*_filter_conditions(user_id, flt))
    )
    return int((await db.execute(query)).scalar_one())


async def create_transaction(
    db: AsyncSession,
    user_id: str,
    body: TransactionCreate,
    *,
    source: str = "user",
    category_source: str | None = None,
    commit: bool = True,
) -> TransactionResponse:
    """Add a manual row. `source` is who wrote the notes (`user` or `agent`); `category_source` is
    stored with a category given here (the dashboard leaves it empty). With `commit=False` the
    caller commits, so an audit row can be part of the same transaction."""
    await get_owned(db, Account, user_id, body.account_id)
    await check_owned(db, Category, user_id, body.category_id)
    # a manual row moves the account's booked balance: same lock as an import, chain refreshed after
    await reconcile.lock_accounts(db, [body.account_id])
    txn = Transaction(
        user_id=user_id,
        **body.model_dump(),
        notes_source=source if body.notes else None,
        category_source=category_source if body.category_id else None,
    )
    db.add(txn)
    await db.flush()
    await reconcile.refresh_accounts(db, user_id, [body.account_id])
    if commit:
        await db.commit()
        await db.refresh(txn)
    return TransactionResponse.model_validate(txn)


def _response(
    txn: Transaction, cat: Category | None, parent: Category | None, with_bank_text: bool = False
) -> TransactionResponse:
    """`with_bank_text` (dashboard lists only) adds what the bank sent; every other caller gets the base row."""
    r = (ActivityTransactionResponse if with_bank_text else TransactionResponse).model_validate(txn)
    r.category_name = cat.name if cat else None
    r.parent_category_name = parent.name if parent else None
    if isinstance(r, ActivityTransactionResponse):
        r.derived = txn.source == "derived"
    return r


async def _with_split_counts(
    db: AsyncSession, user_id: str, rows: list[TransactionResponse]
) -> list[TransactionResponse]:
    counts = await split_counts(db, user_id, [r.id for r in rows])
    for r in rows:
        r.split_count = counts.get(r.id, 0)
    return rows


async def get_transaction(db: AsyncSession, user_id: str, transaction_id: str) -> TransactionResponse:
    """One transaction as the lists show it; `TransactionNotFoundError` for an unknown or foreign id."""
    ParentCat = aliased(Category)
    row = (
        await db.execute(
            select(Transaction, Category, ParentCat)
            .outerjoin(Category, Transaction.category_id == Category.id)
            .outerjoin(ParentCat, Category.parent_id == ParentCat.id)
            .where(Transaction.id == transaction_id, Transaction.user_id == user_id)
        )
    ).first()
    if row is None:
        raise TransactionNotFoundError(transaction_id)
    return (await _with_split_counts(db, user_id, [_response(*row)]))[0]


async def get_transactions(db: AsyncSession, user_id: str, ids: list[str]) -> list[TransactionResponse]:
    """The owned rows among `ids`, as the lists show them (unknown, foreign and malformed ids are absent)."""
    if not ids:
        return []
    ParentCat = aliased(Category)
    rows = (
        await db.execute(
            select(Transaction, Category, ParentCat)
            .outerjoin(Category, Transaction.category_id == Category.id)
            .outerjoin(ParentCat, Category.parent_id == ParentCat.id)
            .where(Transaction.id.in_(ids), Transaction.user_id == user_id)
        )
    ).all()
    return await _with_split_counts(db, user_id, [_response(*row) for row in rows])


async def update_transaction(
    db: AsyncSession,
    user_id: str,
    transaction_id: str,
    body: TransactionUpdate,
    *,
    source: str = "user",
) -> TransactionResponse:
    """Edit a transaction. (Only category, notes and merchant can change here, none of which moves a
    balance, so the statement chain needs no refresh.) A category set here is recorded as `category_source = source` (`user` or
    `agent`), which makes later imports keep it when they merge a statement line into the row."""
    result = await db.execute(
        select(Transaction).where(and_(Transaction.id == transaction_id, Transaction.user_id == user_id))
    )
    txn = result.scalar_one_or_none()
    if not txn:
        raise TransactionNotFoundError(transaction_id)

    await check_owned(db, Category, user_id, body.category_id)

    old_merchant = txn.merchant
    old_category_id = txn.category_id

    # Only apply actual data fields to the transaction (not control flags)
    # A notes value equal to the stored one (empty string and null count as equal) is not an edit: it
    # neither rewrites the note nor stamps who wrote it.
    notes_changed = body.notes is not None and (body.notes or None) != (txn.notes or None)
    for field in ("category_id", "notes", "merchant"):
        value = getattr(body, field, None)
        if value is not None and (field != "notes" or notes_changed):
            setattr(txn, field, value)
    if notes_changed:
        # An emptied note is no note: stored as null, with nobody named as its writer.
        txn.notes = body.notes or None
        txn.notes_source = (
            source if body.notes else None
        )  # a person's notes make the row "edited" (see `expire`)
    if body.category_id is not None:
        txn.category_source = source
        txn.category_confidence = None
        # a category set on the transaction itself ends its split: the category is now the whole truth
        await db.execute(delete(TransactionSplit).where(TransactionSplit.transaction_id == transaction_id))

    merchant_changed = body.merchant and body.merchant != old_merchant
    category_changed = body.category_id and body.category_id != old_category_id

    # Build conditions for finding related transactions
    should_bulk_merchant = merchant_changed and body.apply_merchant_to_all
    should_bulk_category = category_changed and body.apply_category_to_all

    skipped_split = 0
    bulk_changed = 0
    if should_bulk_merchant or should_bulk_category:
        conditions = [
            Transaction.user_id == user_id,
            Transaction.merchant == old_merchant,
            Transaction.id != transaction_id,
        ]
        # Scope by description if provided (e.g. only "carvolution" notes, not all "revolut")
        if body.description_filter:
            conditions.append(
                Transaction.notes.ilike(f"%{escape_like(body.description_filter)}%", escape=LIKE_ESCAPE)
            )

        others = (await db.execute(select(Transaction).where(and_(*conditions)))).scalars().all()
        split_ids = (
            set(await split_counts(db, user_id, [o.id for o in others])) if should_bulk_category else set()
        )
        for other in others:
            if should_bulk_merchant and body.merchant:
                other.merchant = body.merchant
            if should_bulk_category:
                if other.id in split_ids:  # a split is its own decision: keep its parts
                    skipped_split += 1
                    continue
                if other.category_id != body.category_id:
                    bulk_changed += 1
                other.category_id = body.category_id
                other.category_source = source
                other.category_confidence = None

    # Upsert Merchant DB rule so future imports auto-categorize correctly
    final_merchant = body.merchant or old_merchant
    final_category = body.category_id or old_category_id
    if final_merchant and final_merchant != "Pending" and final_category:
        # Include description_filter as a pattern so future imports with that keyword also match
        await upsert_merchant_rule(
            db,
            user_id,
            final_merchant,
            old_merchant if merchant_changed else None,
            final_category,
            extra_pattern=body.description_filter,
        )

    await db.commit()
    await db.refresh(txn)
    return TransactionResponse.model_validate(txn).model_copy(
        update={"bulk_skipped_split": skipped_split, "bulk_changed": bulk_changed}
    )


async def count_same_merchant(db: AsyncSession, user_id: str, transaction_id: str) -> int:
    """How many OTHER transactions "use this category for my other payments" would reach: the same
    merchant name, not void, not split (a split is its own decision and is skipped)."""
    txn = await get_owned(db, Transaction, user_id, transaction_id)
    split_ids = select(TransactionSplit.transaction_id)
    query = select(func.count(Transaction.id)).where(
        Transaction.user_id == user_id,
        Transaction.merchant == txn.merchant,
        Transaction.id != transaction_id,
        Transaction.status != "void",
        Transaction.id.not_in(split_ids),
    )
    return int((await db.execute(query)).scalar_one())


def _soft_delete(txn: Transaction) -> None:
    """Void instead of delete: the row keeps its reference and key, so re-importing an overlapping
    statement does not bring it back. It is hidden from lists and stats and can be restored from
    the review queue."""
    txn.status = "void"
    txn.void_reason = DELETED_BY_USER
    txn.pending_expires_at = None
    txn.needs_review = False
    txn.review_reason = None


async def locked_rows(db: AsyncSession, user_id: str, ids: list[str]) -> list[Transaction]:
    """The rows with these ids, read again AFTER the advisory locks of their accounts are held (sorted
    order), so an import that merged one of them a moment ago is seen. Foreign ids raise."""
    rows = await get_owned_many(db, Transaction, user_id, ids)
    await reconcile.lock_accounts(db, [r.account_id for r in rows])
    fresh = await db.execute(
        select(Transaction)
        .where(Transaction.user_id == user_id, Transaction.id.in_([r.id for r in rows]))
        .execution_options(populate_existing=True)
    )
    return list(fresh.scalars().all())


async def soft_delete_rows(
    db: AsyncSession, user_id: str, rows: list[Transaction], *, commit: bool = True
) -> None:
    """Soft-delete rows already read under their account locks (`locked_rows`). With
    `commit=False` the caller commits, so an audit row can be part of the same transaction."""
    accounts = {r.account_id for r in rows}
    changed_balance = any(r.status == "booked" for r in rows)
    for row in rows:
        _soft_delete(row)
    await db.flush()
    for row in rows:
        await settle.on_voided(db, user_id, row)  # a deleted bill voids its card stand-in, and so on
    await db.flush()
    if changed_balance:
        await reconcile.refresh_accounts(db, user_id, accounts)  # the balance moved (linked accounts too)
    if commit:
        await db.commit()


async def delete_transaction(db: AsyncSession, user_id: str, transaction_id: str) -> None:
    """Delete a single transaction (soft: see `_soft_delete`). Scoped to the owning user. The account
    chain is refreshed under the account lock, so statements it breaks show as `mismatch` and heal
    when the row is restored."""
    try:
        rows = await locked_rows(db, user_id, [transaction_id])
    except NotOwnedError:
        raise TransactionNotFoundError(transaction_id) from None
    await soft_delete_rows(db, user_id, rows)


async def bulk_categorize(
    db: AsyncSession, user_id: str, transaction_ids: list[str], category_id: str, *, source: str = "user"
) -> int:
    """Set category_id on every listed transaction.

    The category and every transaction id must belong to user_id (NotOwnedError
    otherwise, nothing is changed). Returns the number of transactions updated; retrains the
    user's ML classifier afterwards (same behavior on both surfaces).
    """
    if not transaction_ids:
        return 0
    await get_owned(db, Category, user_id, category_id)
    txns = await get_owned_many(db, Transaction, user_id, transaction_ids)
    for txn in txns:
        txn.category_id = category_id
        txn.category_source = source
        txn.category_confidence = None
    # a category set on the transaction itself ends its split (the same rule as a single edit)
    await db.execute(
        delete(TransactionSplit).where(TransactionSplit.transaction_id.in_([t.id for t in txns]))
    )
    await db.commit()
    if txns:
        from app.services import classifier

        await classifier.train_classifier(db, user_id)
    return len(txns)


async def restore_categories(
    db: AsyncSession, user_id: str, rows: list[tuple[str, str | None, str | None, float | None]]
) -> int:
    """Undo a bulk category change: set each row back to the (category, source, confidence) it had.
    Rows are (transaction id, category id or None, source or None, confidence or None). Every
    transaction and category must belong to user_id (NotOwnedError otherwise, nothing is changed).
    A row that was split is not restored to its split (the bulk change ended it; the UI leaves split rows out)."""
    if not rows:
        return 0
    txns = {t.id: t for t in await get_owned_many(db, Transaction, user_id, [r[0] for r in rows])}
    for wanted in {r[1] for r in rows if r[1]}:
        await get_owned(db, Category, user_id, wanted)
    for txn_id, category_id, source, confidence in rows:
        txn = txns[txn_id]
        txn.category_id = category_id
        txn.category_source = source
        txn.category_confidence = None if confidence is None else Decimal(str(confidence))
    await db.commit()
    from app.services import classifier

    await classifier.train_classifier(db, user_id)
    return len(rows)


async def categorize_manually(
    db: AsyncSession,
    user_id: str,
    transaction_id: str,
    category_id: str,
    *,
    apply_to_all: bool = True,
    new_merchant: str | None = None,
) -> dict[str, str | int]:
    """The dashboard's "categorize this one" action: set the category (recorded as the user's),
    optionally rename the merchant, and by default do the same to every transaction with the same
    merchant name. A merchant rule is stored so future imports file the same way, and the classifier
    is retrained afterwards."""
    from app.services import classifier

    txn = await get_owned(db, Transaction, user_id, transaction_id)
    await get_owned(db, Category, user_id, category_id)

    # Capture original merchant BEFORE rename for apply_to_all query
    original_merchant = txn.merchant
    renamed = 0

    txn.category_id = category_id
    txn.category_source = "user"
    txn.category_confidence = None
    if new_merchant:
        txn.merchant = new_merchant
        renamed += 1
    updated = 1

    # Apply to all transactions with the same (original) merchant name
    if apply_to_all and original_merchant:
        others = await db.execute(
            select(Transaction).where(
                and_(
                    Transaction.user_id == user_id,
                    Transaction.merchant == original_merchant,
                    Transaction.id != txn.id,
                )
            )
        )
        for other in others.scalars().all():
            other.category_id = category_id
            other.category_source = "user"
            other.category_confidence = None
            updated += 1
            if new_merchant:
                other.merchant = new_merchant
                renamed += 1

    # Upsert Merchant DB rule so future imports auto-categorize correctly
    final_merchant_name = new_merchant or original_merchant
    if final_merchant_name and final_merchant_name != "Pending":
        await upsert_merchant_rule(db, user_id, final_merchant_name, original_merchant, category_id)

    await db.commit()
    await classifier.train_classifier(db, user_id)

    result: dict[str, str | int] = {"status": "ok", "updated": updated, "merchant": final_merchant_name}
    if new_merchant:
        result["renamed_to"] = new_merchant
        result["renamed"] = renamed
    return result


async def bulk_delete_transactions(db: AsyncSession, user_id: str, transaction_ids: list[str]) -> int:
    """Delete (soft) every transaction in the list.

    Every id must belong to user_id (NotOwnedError otherwise, nothing is deleted). Returns the
    number of rows deleted.
    """
    if not transaction_ids:
        return 0
    txns = await locked_rows(db, user_id, transaction_ids)
    await soft_delete_rows(db, user_id, txns)
    return len(txns)


async def upsert_merchant_rule(
    db: AsyncSession,
    user_id: str,
    merchant_name: str,
    original_name: str | None,
    category_id: str,
    extra_pattern: str | None = None,
) -> None:
    """Create or update a Merchant DB entry so future imports auto-categorize.

    Builds patterns from both the new merchant name and the original name
    (plus an optional extra pattern, e.g. a description-filter keyword).
    Always scoped to `user_id`: a previous copy of this helper (in the agent
    router) queried Merchant by name only, which could match another user's
    rule; that bug is fixed by consolidating on this implementation.
    """
    patterns_set: set[str] = set()
    for name in (merchant_name, original_name):
        if name:
            cleaned = name.strip().lower()
            if cleaned:
                patterns_set.add(cleaned)
                for word in cleaned.split():
                    if len(word) >= 4 and word not in ("gmbh", "sarl", "bank", "card", "payment", "services"):
                        patterns_set.add(word)
    if extra_pattern:
        cleaned = extra_pattern.strip().lower()
        if cleaned:
            patterns_set.add(cleaned)

    if not patterns_set:
        return

    result = await db.execute(
        select(Merchant).where(and_(Merchant.name == merchant_name, Merchant.user_id == user_id))
    )
    existing = result.scalar_one_or_none()

    if existing:
        existing.default_category_id = category_id
        merchant_id = existing.id
    else:
        merchant = Merchant(
            user_id=user_id,
            name=merchant_name,
            default_category_id=category_id,
            is_system=False,
        )
        db.add(merchant)
        await db.flush()
        merchant_id = merchant.id
    await set_patterns(db, user_id, merchant_id, sorted(patterns_set), replace=False)


async def list_categories(db: AsyncSession, user_id: str) -> list[Category]:
    result = await db.execute(
        select(Category).where(Category.user_id == user_id).order_by(Category.name, Category.id)
    )
    return list(result.scalars().all())


async def add_category(db: AsyncSession, user_id: str, body) -> Category:
    """Add a category the way the dashboard does (parent checked, least used data hue) without committing."""
    await check_owned(db, Category, user_id, body.parent_id)
    fields = body.model_dump()
    if fields.get("color_index") is None:
        fields["color_index"] = await colors.next_category_color(db, user_id)
    cat = Category(user_id=user_id, **fields)
    db.add(cat)
    await db.flush()
    return cat


async def create_category(db: AsyncSession, user_id: str, body) -> Category:
    cat = await add_category(db, user_id, body)
    await db.commit()
    await db.refresh(cat)
    return cat


async def update_category(db: AsyncSession, user_id: str, category_id: str, body: CategoryUpdate) -> Category:
    """Rename a category or change its icon, colour or data hue; fields left out stay."""
    cat = await get_owned(db, Category, user_id, category_id)
    changes = body.model_dump(exclude_unset=True)
    if changes.get("name") is None:
        changes.pop("name", None)
    if "color_index" in changes:
        colors.check_index(changes["color_index"])
    for field, value in changes.items():
        setattr(cat, field, value)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise Conflict("A category with this name already exists here") from None
    await db.refresh(cat)
    return cat
