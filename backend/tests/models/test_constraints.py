"""Database constraints from the schema: uniqueness, CHECKs and cascades."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import delete, func, insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import Base
from app.models import (
    Account,
    AgentIdempotency,
    AgentKey,
    AgentUndo,
    AuditLog,
    BalanceObservation,
    Budget,
    CardStatement,
    CategorizationRule,
    Category,
    DailyClose,
    HoldingColor,
    ImportBatch,
    ImportProfile,
    JobRun,
    LoanScenario,
    LoginFailure,
    MailCursor,
    Merchant,
    Milestone,
    Notification,
    PortfolioSnapshot,
    Quote,
    RecoveryCode,
    RecurringExpense,
    SavingsGoal,
    StockPosition,
    StockTransaction,
    SymbolClassification,
    Transaction,
    TransactionSplit,
    User,
    UserSession,
    UserSetting,
    WatchlistItem,
)
from app.models.planning import SubscriptionState
from app.models.qr_bills import QrBill
from app.models.trips import NameCheck, Trip

UserFactory = Callable[..., Awaitable[User]]
TODAY = date(2026, 3, 1)
NOW = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)


async def _account(db: AsyncSession, owner: User, name: str = "Main", **fields: Any) -> Account:
    fields.setdefault("kind", "bank")
    acct = Account(user_id=owner.id, name=name, currency="CHF", **fields)
    db.add(acct)
    await db.flush()
    return acct


def _txn(owner: User, acct: Account, **fields: Any) -> Transaction:
    values: dict[str, Any] = {
        "user_id": owner.id,
        "account_id": acct.id,
        "status": "booked",
        "date": TODAY,
        "booking_date": TODAY,
        "amount": -10,
        "currency": "CHF",
        "merchant": "Shop",
        "source": "valiant_camt053",
    }
    values.update(fields)
    return Transaction(**values)


async def _flush_in_savepoint(db: AsyncSession, rows: tuple[Any, ...]) -> None:
    async with db.begin_nested():
        db.add_all(rows)
        await db.flush()


async def _execute_in_savepoint(db: AsyncSession, statement: Any) -> None:
    async with db.begin_nested():
        await db.execute(statement)


async def _rejected(db: AsyncSession, *rows: Any) -> None:
    """Flush `rows` inside a savepoint and require the database to refuse them."""
    with pytest.raises(IntegrityError):
        await _flush_in_savepoint(db, rows)


async def test_external_ref_unique_per_user_account_source(db: AsyncSession, user: UserFactory) -> None:
    first, second = await user(), await user()
    acct_first = await _account(db, first)
    acct_second = await _account(db, second)

    db.add(_txn(first, acct_first, external_ref="REF-1"))
    db.add(_txn(second, acct_second, external_ref="REF-1"))
    await db.flush()  # the same ref on another user is fine

    db.add(_txn(first, acct_first, external_ref="REF-2", amount=-1))
    db.add(_txn(first, acct_first, external_ref="REF-2", amount=-2, source="viseca_csv"))
    await db.flush()  # the same ref from another source is fine

    await _rejected(db, _txn(first, acct_first, external_ref="REF-1", amount=-3))

    # Rows without a reference never collide.
    db.add_all([_txn(first, acct_first), _txn(first, acct_first)])
    await db.flush()


async def test_user_settings_unique_key(db: AsyncSession, user: UserFactory) -> None:
    owner = await user()
    db.add(UserSetting(user_id=owner.id, key="ai_model", value="a", is_secret=False))
    await db.flush()
    await _rejected(db, UserSetting(user_id=owner.id, key="ai_model", value="b", is_secret=False))
    other = await user()
    db.add(UserSetting(user_id=other.id, key="ai_model", value="b", is_secret=False))
    await db.flush()


async def test_category_name_unique_with_null_parent(db: AsyncSession, user: UserFactory) -> None:
    owner = await user()
    db.add(Category(user_id=owner.id, name="Food", type="expense"))
    await db.flush()
    # NULLS NOT DISTINCT: two root categories with the same name collide.
    await _rejected(db, Category(user_id=owner.id, name="Food", type="expense"))

    parent = (await db.execute(select(Category).where(Category.user_id == owner.id))).scalar_one()
    db.add(Category(user_id=owner.id, name="Food", type="expense", parent_id=parent.id))
    await db.flush()  # same name under a parent is a different category
    await _rejected(db, Category(user_id=owner.id, name="Food", type="expense", parent_id=parent.id))


async def test_booked_requires_booking_date(db: AsyncSession, user: UserFactory) -> None:
    owner = await user()
    acct = await _account(db, owner)
    row = {
        "id": str(uuid.uuid4()),
        "user_id": owner.id,
        "account_id": acct.id,
        "date": TODAY,
        "amount": -10,
        "currency": "CHF",
        "merchant": "Shop",
        "source": "manual",
        "booking_date": None,
    }
    table = Transaction.__table__
    # Core inserts: the ORM would fill a missing booking date for legacy callers.
    with pytest.raises(IntegrityError):
        await _execute_in_savepoint(db, insert(table).values(**row, status="booked"))
    await db.execute(insert(table).values(**row | {"id": str(uuid.uuid4())}, status="pending"))
    await db.execute(
        insert(table).values(**row | {"id": str(uuid.uuid4()), "booking_date": TODAY}, status="booked")
    )


async def test_transaction_checks(db: AsyncSession, user: UserFactory) -> None:
    owner = await user()
    acct = await _account(db, owner)
    await _rejected(db, _txn(owner, acct, status="settled"))
    await _rejected(db, _txn(owner, acct, kind="bogus"))
    await _rejected(db, _txn(owner, acct, original_currency="USD", original_amount=None))
    await _rejected(db, _txn(owner, acct, category_source="magic"))


async def test_ingest_key_requires_source(db: AsyncSession, user: UserFactory) -> None:
    owner = await user()

    def key(**fields: Any) -> AgentKey:
        values: dict[str, Any] = {"user_id": owner.id, "name": "k", "prefix": "fp_x", "scope": "write"}
        values.update(fields)
        values.setdefault("key_hash", uuid.uuid4().hex + uuid.uuid4().hex)
        return AgentKey(**values)

    await _rejected(db, key(scope="ingest"))  # ingest without a source
    await _rejected(db, key(scope="write", ingest_source="viseca_push"))  # source without ingest
    await _rejected(db, key(scope="admin"))
    db.add_all([key(scope="ingest", ingest_source="viseca_push"), key(scope="read")])
    await db.flush()


async def test_account_checks(db: AsyncSession, user: UserFactory) -> None:
    owner = await user()
    bank = await _account(db, owner, "Bank")
    await _rejected(db, Account(user_id=owner.id, name="Odd", kind="savings", currency="CHF"))
    # Only card accounts may point at a settlement account.
    await _rejected(
        db, Account(user_id=owner.id, name="Odd2", kind="bank", currency="CHF", settlement_account_id=bank.id)
    )
    db.add(Account(user_id=owner.id, name="Card", kind="card", currency="CHF", settlement_account_id=bank.id))
    await db.flush()
    # IBAN and card number are unique per user, but only when set.
    db.add_all(
        [
            Account(user_id=owner.id, name="A", kind="bank", currency="CHF"),
            Account(user_id=owner.id, name="B", kind="bank", currency="CHF"),
        ]
    )
    await db.flush()
    db.add(Account(user_id=owner.id, name="C", kind="bank", currency="CHF", iban="CH0000000000000000000"))
    await db.flush()
    await _rejected(
        db, Account(user_id=owner.id, name="D", kind="bank", currency="CHF", iban="CH0000000000000000000")
    )


async def test_email_must_be_lowercase(db: AsyncSession) -> None:
    await _rejected(db, User(email="Mixed@Example.test", password_hash="!", display_name="x"))


async def test_snapshots_unique_with_null_account(db: AsyncSession, user: UserFactory) -> None:
    owner = await user()

    def snap() -> PortfolioSnapshot:
        return PortfolioSnapshot(
            user_id=owner.id,
            snapshot_date=TODAY,
            total_value=1,
            total_cost=1,
            total_pnl=0,
            currency="CHF",
            written_by="job",
        )

    db.add(snap())
    await db.flush()
    await _rejected(db, snap())


async def test_delete_account_cascades_and_nulls(db: AsyncSession, user: UserFactory) -> None:
    owner = await user()
    bank = await _account(db, owner, "Bank")
    card = await _account(db, owner, "Card", kind="card", settlement_account_id=bank.id)
    goal = SavingsGoal(user_id=owner.id, name="g", target_amount=1, linked_account_id=bank.id)
    db.add_all([_txn(owner, bank), goal])
    await db.flush()
    card_id, goal_id = card.id, goal.id

    await db.execute(delete(Account).where(Account.id == bank.id))
    await db.flush()
    db.expire_all()
    assert (await db.execute(select(func.count()).select_from(Transaction))).scalar_one() == 0
    assert (await db.get(Account, card_id)).settlement_account_id is None
    assert (await db.get(SavingsGoal, goal_id)).linked_account_id is None


def _owned_rows(owner: User, ids: dict[str, str]) -> dict[str, Any]:
    """One row per user-owned table, linked through `ids` (account, category, ...)."""
    uid = owner.id
    return {
        "sessions": UserSession(
            user_id=uid,
            token_hash="a" * 64,
            state="active",
            token_version=0,
            last_seen_at=NOW,
            idle_expires_at=NOW + timedelta(days=7),
            expires_at=NOW + timedelta(days=30),
        ),
        "recovery_codes": RecoveryCode(user_id=uid, code_hash="b" * 64),
        "login_failures": LoginFailure(user_id=uid, ip_hash="f" * 64, failed_count=1, last_failed_at=NOW),
        "agent_idempotency": AgentIdempotency(
            user_id=uid, agent_key_id=ids["agent_key"], key_hash="d" * 64, request_hash="e" * 64, response={}
        ),
        "agent_undo": AgentUndo(
            user_id=uid, token_hash="f" * 64, action="transaction.categorize", entries=[], expires_at=NOW
        ),
        "agent_keys": AgentKey(
            id=ids["agent_key"], user_id=uid, name="k", prefix="fp_w", key_hash="c" * 64, scope="write"
        ),
        "audit_log": AuditLog(
            user_id=uid, actor_kind="agent", agent_key_id=ids["agent_key"], action="transaction.update"
        ),
        "balance_observations": BalanceObservation(
            user_id=uid, account_id=ids["account"], observed_at=NOW, balance=1, source="manual"
        ),
        "transactions": _txn(owner, ids["account_row"], id=ids["txn"]),
        "import_batches": ImportBatch(
            id=ids["batch"],
            user_id=uid,
            account_id=ids["account"],
            connector="valiant_camt053",
            filename="f.xml",
            file_sha256="d" * 64,
            size_bytes=1,
            status="committed",
        ),
        "notifications": Notification(
            user_id=uid,
            account_id=ids["account"],
            source="valiant_mail",
            external_id="m1",
            event_at=NOW,
            received_at=NOW,
            status="matched",
            transaction_id=ids["txn"],
            parser_version=1,
        ),
        "card_statements": CardStatement(
            user_id=uid,
            card_account_id=ids["account"],
            bank_transaction_id=ids["txn"],
            bill_date=TODAY,
            amount_due=1,
            status="matched",
        ),
        "mail_cursors": MailCursor(user_id=uid, mailbox="u@h/INBOX", uidvalidity=1, last_uid=1),
        "categories": Category(id=ids["category"], user_id=uid, name="Food", type="expense"),
        "child_category": Category(user_id=uid, name="Groceries", type="expense", parent_id=ids["category"]),
        "merchants": Merchant(id=ids["merchant"], user_id=uid, name="Shop"),
        "categorization_rules": CategorizationRule(
            user_id=uid,
            merchant_id=ids["merchant"],
            match_field="description",
            match_type="contains",
            pattern="shop",
            created_by="user",
            account_id=ids["account"],
        ),
        "budgets": Budget(
            user_id=uid,
            category_id=ids["category"],
            name="b",
            amount=1,
            currency="CHF",
            period="monthly",
            start_date=TODAY,
        ),
        "savings_goals": SavingsGoal(
            user_id=uid, name="g", target_amount=1, currency="CHF", linked_account_id=ids["account"]
        ),
        "milestones": Milestone(user_id=uid, name="m"),
        "recurring_expenses": RecurringExpense(
            user_id=uid,
            name="r",
            amount=1,
            currency="CHF",
            frequency="monthly",
            next_due_date=TODAY,
            account_id=ids["account"],
            merchant_id=ids["merchant"],
        ),
        "user_settings": UserSetting(user_id=uid, key="ai_model", value="x", is_secret=False),
        "import_profiles": ImportProfile(
            user_id=uid, name="p", account_id=ids["account"], mapping={"date": "Datum"}
        ),
        "stock_positions": StockPosition(
            user_id=uid,
            account_id=ids["account"],
            symbol="AAPL",
            name="Apple",
            quantity=1,
            avg_cost_price=1,
            currency="USD",
        ),
        "stock_transactions": StockTransaction(
            user_id=uid,
            account_id=ids["account"],
            symbol="AAPL",
            type="buy",
            quantity=1,
            price=1,
            currency="USD",
            executed_at=NOW,
        ),
        "portfolio_snapshots": PortfolioSnapshot(
            user_id=uid,
            account_id=ids["account"],
            snapshot_date=TODAY,
            total_value=1,
            total_cost=1,
            total_pnl=0,
            currency="CHF",
            written_by="job",
        ),
        "symbol_classifications": SymbolClassification(
            user_id=uid, symbol="AAPL", asset_type="equity", source="user"
        ),
        "holding_colors": HoldingColor(user_id=uid, symbol="AAPL", color_index=0),
        "transaction_splits": TransactionSplit(
            user_id=uid, transaction_id=ids["txn"], category_id=ids["category"], amount=-1
        ),
        "watchlist_items": WatchlistItem(user_id=uid, symbol="NVDA"),
        "trips": Trip(user_id=uid, name="Korea", start_date=NOW.date(), end_date=NOW.date()),
        "name_checks": NameCheck(user_id=uid, key="migros"),
        "subscription_states": SubscriptionState(user_id=uid, key="streamly", status="confirmed"),
        "qr_bills": QrBill(
            user_id=uid,
            payload_hash="0" * 64,
            creditor_name="Muster AG",
            iban="CH0000000000000000000",
            currency="CHF",
            reference_type="NON",
        ),
        "loan_scenarios": LoanScenario(user_id=uid, name="Car", price=1000, term_months=12, interest_pct=0),
        "job_runs": JobRun(user_id=uid, job="mail_poll", started_at=NOW, status="ok"),
    }


# Tables that legitimately keep rows when a user is deleted, with the reason.
GLOBAL_TABLES = {
    "quotes": "market data shared by all users, not user-owned",
    "daily_closes": "market data shared by all users, not user-owned",
    "job_runs": "global jobs (quote refresh) have no user; user runs cascade but the global row stays",
    "audit_log": "the audit trail survives the user (user_id becomes NULL, actor_email keeps who)",
}


async def _count(db: AsyncSession, table: Any) -> int:
    return (await db.execute(select(func.count()).select_from(table))).scalar_one()


async def _second_user_rows(db: AsyncSession, other: User) -> None:
    acct = await _account(db, other, "Other main")
    cat = Category(user_id=other.id, name="Other food", type="expense")
    db.add(cat)
    await db.flush()
    db.add_all(
        [
            _txn(other, acct, category_id=cat.id),
            UserSetting(user_id=other.id, key="ai_model", value="x", is_secret=False),
            WatchlistItem(user_id=other.id, symbol="NVDA"),
            JobRun(user_id=other.id, job="mail_poll", started_at=NOW, status="ok"),
        ]
    )
    await db.flush()


# What the second user owns after `_second_user_rows` (job_runs includes the global run).
OTHER_USER_ROWS = {
    "accounts": 1,
    "transactions": 1,
    "categories": 1,
    "user_settings": 1,
    "watchlist_items": 1,
    "job_runs": 2,
}


async def test_delete_user_cascades_everything(db: AsyncSession, user: UserFactory) -> None:
    owner = await user()  # the `user` fixture also gives them one agent key
    other = await user()
    account = await _account(db, owner, "Main")
    ids = {
        "account": account.id,
        "account_row": account,
        "agent_key": str(uuid.uuid4()),
        "txn": str(uuid.uuid4()),
        "batch": str(uuid.uuid4()),
        "category": str(uuid.uuid4()),
        "merchant": str(uuid.uuid4()),
    }
    rows = _owned_rows(owner, ids)

    # Every table with a user_id in the metadata needs a row here: adding a
    # table without extending this test fails it.
    owned = {t.name for t in Base.metadata.sorted_tables if "user_id" in t.c}
    covered = {"accounts", "child_category"} | set(rows)
    missing = sorted(owned - covered - {"categories"} - set(GLOBAL_TABLES))
    assert not missing, f"user-owned tables without a row in this test: {missing}"

    await db.execute(delete(AgentKey).where(AgentKey.user_id == owner.id))
    db.add(JobRun(user_id=None, job="quotes", started_at=NOW, status="ok"))
    db.add(Quote(symbol="AAPL", price=1, currency="USD", as_of=NOW, fetched_at=NOW))
    db.add(DailyClose(symbol="AAPL", close_date=TODAY, close=1, currency="USD", source="quote"))
    first = ["agent_keys", "categories", "child_category", "merchants", "import_batches", "transactions"]
    for name in [*first, *(n for n in rows if n not in first)]:
        db.add(rows[name])
        await db.flush()
    await _second_user_rows(db, other)

    for table in Base.metadata.sorted_tables:
        if table.name in {"users", "alembic_version"} or table.name in GLOBAL_TABLES:
            continue
        assert await _count(db, table) >= 1, f"{table.name} has no row before the delete"
    assert (
        await db.execute(select(func.count()).select_from(AuditLog).where(AuditLog.user_id == owner.id))
    ).scalar_one() == 1

    owner_id = owner.id
    await db.execute(delete(User).where(User.id == owner_id))
    db.expire_all()

    # The other user's rows are all that is left in the user-owned tables.
    other_counts = {name: await _count(db, Base.metadata.tables[name]) for name in OTHER_USER_ROWS}
    assert other_counts == OTHER_USER_ROWS
    for table in Base.metadata.sorted_tables:
        name = table.name
        if name in GLOBAL_TABLES or name in OTHER_USER_ROWS:
            continue
        expected = 1 if name == "users" else 0  # the second user's own row
        extra = 1 if name == "agent_keys" else 0  # the second user's key from the fixture
        assert await _count(db, table) == expected + extra, f"{name} still has the deleted user's rows"
    # Categories: only the second user's remain, so the parent/child pair went with the user.
    assert other_counts["categories"] == 1
    # Global tables: quotes untouched, the audit row stays and no longer points at a user.
    assert await _count(db, Quote.__table__) == 1
    assert (await db.execute(select(AuditLog.user_id))).scalar_one() is None
    global_runs = (
        await db.execute(select(func.count()).select_from(JobRun).where(JobRun.user_id.is_(None)))
    ).scalar_one()
    assert global_runs == 1


async def test_ownership_is_enforced_by_composite_foreign_keys(db: AsyncSession, user: UserFactory) -> None:
    owner, intruder = await user(), await user()
    acct = await _account(db, owner)
    cat = Category(user_id=owner.id, name="Food", type="expense")
    merchant = Merchant(user_id=owner.id, name="Shop")
    db.add_all([cat, merchant])
    await db.flush()
    txn = _txn(owner, acct)
    db.add(txn)
    await db.flush()

    # A transaction whose user differs from its account's owner is refused.
    await _rejected(db, _txn(intruder, acct))
    # So are other cross-user references.
    await _rejected(db, _txn(intruder, await _account(db, intruder, "Own"), category_id=cat.id))
    await _rejected(db, _txn(intruder, await _account(db, intruder, "Own 2"), merchant_id=merchant.id))
    await _rejected(
        db,
        Budget(
            user_id=intruder.id, category_id=cat.id, name="b", amount=1, period="monthly", start_date=TODAY
        ),
    )
    await _rejected(
        db,
        StockPosition(
            user_id=intruder.id,
            account_id=acct.id,
            symbol="AAPL",
            name="A",
            quantity=1,
            avg_cost_price=1,
            currency="USD",
        ),
    )
    await _rejected(
        db,
        Notification(
            user_id=intruder.id,
            account_id=acct.id,
            source="valiant_mail",
            external_id="x",
            event_at=NOW,
            received_at=NOW,
            status="matched",
            parser_version=1,
        ),
    )
    await _rejected(
        db,
        Account(user_id=intruder.id, name="Card", kind="card", currency="CHF", settlement_account_id=acct.id),
    )
    # The owner's own references are accepted, and a NULL reference is not checked.
    db.add(_txn(owner, acct, category_id=cat.id, merchant_id=merchant.id, amount=-2))
    db.add(_txn(owner, acct, amount=-3))
    await db.flush()
