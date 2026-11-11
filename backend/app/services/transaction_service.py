"""Business logic for transactions and categories.

Shared between the JWT-authenticated dashboard router (transactions.py) and
the API-key agent router (agent_finance_router.py) so the two surfaces can't
drift out of sync. Routers stay thin: parse/validate the request, call into
this module, shape the response.
"""

from datetime import date

from sqlalchemy import and_, desc, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.ingest import reconcile, settle
from app.ingest.expire import DELETED_BY_USER
from app.models.account import Account
from app.models.categorization import Category, Merchant
from app.models.ledger import Transaction
from app.schemas.finance import TransactionCreate, TransactionResponse, TransactionUpdate
from app.services.merchant_patterns import set_patterns
from app.services.ownership import NotOwnedError, check_owned, get_owned, get_owned_many


class TransactionNotFoundError(Exception):
    """Raised when a transaction_id doesn't exist (or isn't owned by the user)."""

    def __init__(self, transaction_id: str):
        self.transaction_id = transaction_id
        super().__init__(f"Transaction not found: {transaction_id}")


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
) -> list[TransactionResponse]:
    """List transactions for a user, with optional filters. Void rows (expired or contradicted
    pending rows, kept for audit) are hidden unless `include_void`.

    `category_id` (exact id match) and `category_name` (join on Category.name)
    are both supported since the dashboard surface filters by id and the agent
    surface filters by human-readable category name.
    """
    ParentCat = aliased(Category)
    query = (
        select(Transaction, Category, ParentCat)
        .outerjoin(Category, Transaction.category_id == Category.id)
        .outerjoin(ParentCat, Category.parent_id == ParentCat.id)
        .where(Transaction.user_id == user_id)
    )
    if not include_void:
        query = query.where(Transaction.status != "void")
    if category_id:
        query = query.where(Transaction.category_id == category_id)
    if category_name:
        query = query.where(Category.name == category_name)
    if from_date:
        query = query.where(Transaction.date >= from_date)
    if to_date:
        query = query.where(Transaction.date <= to_date)
    if search:
        query = query.where(Transaction.merchant.ilike(f"%{search}%"))

    query = query.order_by(desc(Transaction.date)).limit(limit).offset(offset)
    result = await db.execute(query)

    responses = []
    for txn, cat, parent_cat in result.all():
        r = TransactionResponse.model_validate(txn)
        r.category_name = cat.name if cat else None
        r.parent_category_name = parent_cat.name if parent_cat else None
        responses.append(r)
    return responses


async def create_transaction(db: AsyncSession, user_id: str, body: TransactionCreate) -> TransactionResponse:
    await get_owned(db, Account, user_id, body.account_id)
    await check_owned(db, Category, user_id, body.category_id)
    # a manual row moves the account's booked balance: same lock as an import, chain refreshed after
    await reconcile.lock_accounts(db, [body.account_id])
    txn = Transaction(user_id=user_id, **body.model_dump(), notes_source="user" if body.notes else None)
    db.add(txn)
    await db.flush()
    await reconcile.refresh_accounts(db, user_id, [body.account_id])
    await db.commit()
    await db.refresh(txn)
    return TransactionResponse.model_validate(txn)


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
    for field in ("category_id", "notes", "merchant"):
        value = getattr(body, field, None)
        if value is not None:
            setattr(txn, field, value)
    if body.notes is not None:
        txn.notes_source = source  # provenance: a person's notes make the row "edited" (see `expire`)
    if body.category_id is not None:
        txn.category_source = source
        txn.category_confidence = None

    merchant_changed = body.merchant and body.merchant != old_merchant
    category_changed = body.category_id and body.category_id != old_category_id

    # Build conditions for finding related transactions
    should_bulk_merchant = merchant_changed and body.apply_merchant_to_all
    should_bulk_category = category_changed and body.apply_category_to_all

    if should_bulk_merchant or should_bulk_category:
        conditions = [
            Transaction.user_id == user_id,
            Transaction.merchant == old_merchant,
            Transaction.id != transaction_id,
        ]
        # Scope by description if provided (e.g. only "carvolution" notes, not all "revolut")
        if body.description_filter:
            conditions.append(Transaction.notes.ilike(f"%{body.description_filter}%"))

        others = await db.execute(select(Transaction).where(and_(*conditions)))
        for other in others.scalars().all():
            if should_bulk_merchant:
                other.merchant = body.merchant
            if should_bulk_category:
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
    return TransactionResponse.model_validate(txn)


def _soft_delete(txn: Transaction) -> None:
    """Void instead of delete: the row keeps its reference and key, so re-importing an overlapping
    statement does not bring it back. It is hidden from lists and stats and can be restored from
    the review queue."""
    txn.status = "void"
    txn.void_reason = DELETED_BY_USER
    txn.pending_expires_at = None
    txn.needs_review = False
    txn.review_reason = None


async def _locked_rows(db: AsyncSession, user_id: str, ids: list[str]) -> list[Transaction]:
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


async def _soft_delete_rows(db: AsyncSession, user_id: str, rows: list[Transaction]) -> None:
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
    await db.commit()


async def delete_transaction(db: AsyncSession, user_id: str, transaction_id: str) -> None:
    """Delete a single transaction (soft: see `_soft_delete`). Scoped to the owning user. The account
    chain is refreshed under the account lock, so statements it breaks show as `mismatch` and heal
    when the row is restored."""
    try:
        rows = await _locked_rows(db, user_id, [transaction_id])
    except NotOwnedError:
        raise TransactionNotFoundError(transaction_id) from None
    await _soft_delete_rows(db, user_id, rows)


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
    await db.commit()
    if txns:
        from app.services import classifier

        await classifier.train_classifier(db, user_id)
    return len(txns)


async def bulk_delete_transactions(db: AsyncSession, user_id: str, transaction_ids: list[str]) -> int:
    """Delete (soft) every transaction in the list.

    Every id must belong to user_id (NotOwnedError otherwise, nothing is deleted). Returns the
    number of rows deleted.
    """
    if not transaction_ids:
        return 0
    txns = await _locked_rows(db, user_id, transaction_ids)
    await _soft_delete_rows(db, user_id, txns)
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
    result = await db.execute(select(Category).where(Category.user_id == user_id).order_by(Category.name))
    return list(result.scalars().all())


async def create_category(db: AsyncSession, user_id: str, body) -> Category:
    await check_owned(db, Category, user_id, body.parent_id)
    cat = Category(user_id=user_id, **body.model_dump())
    db.add(cat)
    await db.commit()
    await db.refresh(cat)
    return cat
