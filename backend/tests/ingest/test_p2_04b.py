"""P2-04b: defects an independent re-review found in the statement import pipeline.

Each test names the way the ledger could double count or get stuck."""

from __future__ import annotations

import itertools
from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.core import clock
from app.core.errors import Conflict, Invalid
from app.ingest import batches, dedup, expire
from app.models.account import Account
from app.models.audit import AuditLog
from app.models.categorization import Category
from app.models.ledger import ImportBatch, Notification, Transaction
from app.schemas.finance import TransactionCreate, TransactionUpdate
from app.services import accounts, imports, review, transaction_service
from app.services.ownership import NotOwnedError
from tests.fixtures.users import ensure_user
from tests.ingest.helpers import (
    actor,
    add_pending,
    camt,
    entry,
    make_account,
    rows_of,
    run_import,
    valiant_csv,
)

OTHER_USER = "00000000-0000-4000-8000-000000000002"


async def _account(db, user_id) -> Account:
    return (await db.execute(select(Account).where(Account.user_id == user_id))).scalar_one()


def month(start: str, end: str, opening: str, entries, stmt_id: str = "S"):
    return camt(entries, start=start, end=end, opening=opening, stmt_id=stmt_id)


async def _batches(db, user_id) -> list[ImportBatch]:
    return list(
        (
            await db.execute(
                select(ImportBatch).where(ImportBatch.user_id == user_id).order_by(ImportBatch.period_end)
            )
        )
        .scalars()
        .all()
    )


async def _refresh(db, *rows) -> None:
    for row in rows:
        await db.refresh(row)


JAN = month(
    "2026-01-01",
    "2026-01-31",
    "500.00",
    [entry("2026-01-05", "-10.00", "Shop A", ref="J1"), entry("2026-01-06", "-20.00", "Shop B", ref="J2")],
    "S1",
)
FEB = month("2026-02-01", "2026-02-28", "470.00", [entry("2026-02-05", "-30.00", "Shop C", ref="F1")], "S2")


async def _two_balanced_months(db, user_id):
    await run_import(db, user_id, JAN, "jan.xml")
    await run_import(db, user_id, FEB, "feb.xml")
    account = await _account(db, user_id)
    assert [b.reconciliation for b in await _batches(db, user_id)] == ["balanced", "balanced"]
    return account


# --------------------------------------------------------------------------- 1a. pending rows always end


async def test_every_pending_row_gets_an_expiry(db, user_id):
    account = await make_account(db, user_id)
    row = await add_pending(db, user_id, account.id, date(2026, 3, 1), "-5.00")
    assert row.pending_expires_at is not None
    assert timedelta(days=39) < row.pending_expires_at - clock.utcnow() <= timedelta(days=40)
    # a row that BECOMES pending (restored, reverted) gets one too
    booked = Transaction(
        user_id=user_id,
        account_id=account.id,
        date=date(2026, 3, 1),
        merchant="X",
        amount=Decimal("-1"),
        currency="CHF",
    )
    db.add(booked)
    await db.flush()
    assert booked.pending_expires_at is None
    booked.status, booked.booking_date = "pending", None
    await db.flush()
    assert booked.pending_expires_at is not None


async def test_database_refuses_a_pending_row_without_an_expiry(db, user_id):
    account = await make_account(db, user_id)
    with pytest.raises(IntegrityError):
        async with db.begin_nested():
            await db.execute(
                text(
                    "INSERT INTO transactions (id, user_id, account_id, status, date, amount, currency,"
                    " merchant, source) VALUES (gen_random_uuid(), :u, :a, 'pending', '2026-03-01',"
                    " -1, 'CHF', 'X', 'manual')"
                ),
                {"u": user_id, "a": account.id},
            )


async def test_a_pending_row_without_an_explicit_expiry_is_still_expired_by_the_job(db, user_id):
    account = await make_account(db, user_id)
    row = await add_pending(db, user_id, account.id, date(2026, 3, 1), "-5.00")
    assert await expire.expire_pending(db, clock.utcnow() + timedelta(days=41)) == 1
    await db.refresh(row)
    assert (row.status, row.void_reason) == ("void", "expired")


async def test_the_legacy_poller_sets_an_expiry_and_system_notes(db, user_id, monkeypatch):
    from app.services import gmail_poller
    from app.services import settings as settings_svc

    raw = (
        b"From: noreply@valiant.ch\n"
        b"Authentication-Results: mx.google.com; dkim=pass header.i=@valiant.ch header.s=s\n"
        b"Date: Mon, 02 Nov 2026 10:00:00 +0000\n\n"
        b"Belastung von CHF 30.02 auf dem Konto main. Neuer Saldo CHF 6'170.84."
    )

    class FakeIMAP:
        def __init__(self, *a, **k):
            pass

        def login(self, *a):
            pass

        def select(self, *a):
            pass

        def logout(self):
            pass

        def uid(self, cmd, _charset, *args):
            return ("OK", [b"5"]) if cmd == "search" else ("OK", [(b"5", raw)])

    monkeypatch.setattr(gmail_poller.imaplib, "IMAP4_SSL", FakeIMAP)
    await settings_svc.set_setting(db, user_id, "gmail_address", "me@example.com")
    await settings_svc.set_setting(db, user_id, "gmail_app_password", "pw")
    await db.commit()
    assert (await gmail_poller.poll_gmail(db, user_id))["new_transactions"] == 1
    row = (await db.execute(select(Transaction).where(Transaction.user_id == user_id))).scalar_one()
    assert row.status == "pending" and row.pending_expires_at is not None
    # the poller's own note is not an edit by a person
    assert row.notes and row.notes_source == "system" and not expire.edited_by_person(row)


# --------------------------------------------------------------------------- 1b. authority at refresh time


async def test_the_first_statement_voids_once_a_successor_confirms_it(db, user_id):
    march = month("2026-03-01", "2026-03-31", "100.00", [entry("2026-03-10", "-12.30", "Bakery", ref="R1")])
    april = month(
        "2026-04-01", "2026-04-30", "87.70", [entry("2026-04-05", "-5.00", "Kiosk", ref="R2")], "S2"
    )
    await run_import(db, user_id, march, "march.xml")
    account = await _account(db, user_id)
    stale = await add_pending(db, user_id, account.id, date(2026, 3, 5), "-99.00")
    again = await run_import(db, user_id, march, "march2.xml")  # a duplicate file: nothing changes
    assert again.duplicate_file
    await db.refresh(stale)
    assert stale.status == "pending"  # a lone statement is only `unverified`
    report = await run_import(db, user_id, april, "april.xml")
    await db.refresh(stale)
    # March turned `balanced` during the chain refresh: its statement authority applies now
    assert (stale.status, stale.void_reason) == ("void", "not_in_statement")
    assert [b.reconciliation for b in await _batches(db, user_id)] == ["balanced", "balanced"]
    assert report.statements[0].voided == 0  # April itself voided nothing; March's voids are March's


async def test_a_batch_that_heals_from_mismatch_applies_its_authority(db, user_id):
    account = await _two_balanced_months(db, user_id)
    jan_row = next(r for r in await rows_of(db, account.id) if r.external_ref == "J2")
    await transaction_service.delete_transaction(db, user_id, jan_row.id)
    stale = await add_pending(db, user_id, account.id, date(2026, 1, 8), "-77.00")
    assert [b.reconciliation for b in await _batches(db, user_id)] == ["mismatch", "mismatch"]
    await review.restore_transaction(db, user_id, jan_row.id)
    await db.refresh(stale)
    assert (stale.status, stale.void_reason) == ("void", "not_in_statement")


async def test_notes_an_automatic_source_wrote_are_not_an_edit(db, user_id):
    feb = camt(
        [entry("2026-02-10", "-5.00", "Earlier", ref="F1")],
        start="2026-02-01",
        end="2026-02-28",
        opening="105.00",
    )
    await run_import(db, user_id, feb, "feb.xml")
    account = await _account(db, user_id)
    auto = await add_pending(
        db, user_id, account.id, date(2026, 3, 5), "-1.00", notes="Email notification", notes_source="system"
    )
    mine = await add_pending(
        db, user_id, account.id, date(2026, 3, 6), "-2.00", notes="mine", notes_source="user"
    )
    unlabelled = await add_pending(db, user_id, account.id, date(2026, 3, 7), "-3.00", notes="no provenance")
    march = month("2026-03-01", "2026-03-31", "100.00", [entry("2026-03-10", "-12.30", "Bakery", ref="R1")])
    await run_import(db, user_id, march, "march.xml")
    await _refresh(db, auto, mine, unlabelled)
    assert (auto.status, auto.needs_review) == ("void", False)
    assert (unlabelled.status, unlabelled.needs_review) == ("void", False)
    assert (mine.status, mine.needs_review, mine.review_reason) == ("void", True, "not_in_statement")


async def test_notes_written_through_the_service_carry_their_source(db, user_id):
    account = await make_account(db, user_id)
    created = await transaction_service.create_transaction(
        db,
        user_id,
        TransactionCreate(
            account_id=account.id, date=date(2026, 3, 1), merchant="X", amount="-1.00", notes="a"
        ),
    )
    row = await db.get(Transaction, created.id)
    assert row is not None and row.notes_source == "user"
    await transaction_service.update_transaction(
        db, user_id, row.id, TransactionUpdate(notes="b"), source="agent"
    )
    await db.refresh(row)
    assert (row.notes, row.notes_source) == ("b", "agent")


# --------------------------------------------------------------------------- 2. chain refresh and acknowledgement


async def test_deleting_a_statement_row_breaks_the_chain_and_restoring_heals_it(db, user_id):
    account = await _two_balanced_months(db, user_id)
    row = next(r for r in await rows_of(db, account.id) if r.external_ref == "J2")
    await transaction_service.delete_transaction(db, user_id, row.id)
    jan, feb = await _batches(db, user_id)
    assert (jan.reconciliation, jan.reconciliation_diff) == ("mismatch", Decimal("-20.00"))
    assert (feb.reconciliation, feb.reconciliation_diff) == ("mismatch", Decimal("-20.00"))
    await db.refresh(account)
    assert account.reconciled_through is None
    await review.restore_transaction(db, user_id, row.id)
    assert [b.reconciliation for b in await _batches(db, user_id)] == ["balanced", "balanced"]
    await db.refresh(account)
    assert account.reconciled_through == date(2026, 2, 28)


async def test_bulk_delete_and_a_manual_row_refresh_the_chain_too(db, user_id):
    account = await _two_balanced_months(db, user_id)
    rows = {r.external_ref: r for r in await rows_of(db, account.id)}
    await transaction_service.bulk_delete_transactions(db, user_id, [rows["J1"].id])
    assert (await _batches(db, user_id))[0].reconciliation == "mismatch"
    await review.restore_transaction(db, user_id, rows["J1"].id)
    assert (await _batches(db, user_id))[0].reconciliation == "balanced"
    await transaction_service.create_transaction(
        db,
        user_id,
        TransactionCreate(account_id=account.id, date=date(2026, 1, 20), merchant="Cash", amount="-4.00"),
    )
    jan = (await _batches(db, user_id))[0]
    assert (jan.reconciliation, jan.reconciliation_diff) == ("mismatch", Decimal("4.00"))


async def test_accept_difference_continues_the_chain_without_touching_the_ledger(db, user_id):
    account = await _two_balanced_months(db, user_id)
    row = next(r for r in await rows_of(db, account.id) if r.external_ref == "J2")
    await transaction_service.delete_transaction(db, user_id, row.id)
    jan, feb = await _batches(db, user_id)
    queue = await review.get_queue(db, user_id)
    assert "accept_difference" in next(i for i in queue.items if i.id == jan.id).actions
    before = [(r.id, r.status, r.amount) for r in await rows_of(db, account.id)]
    with pytest.raises(Invalid):  # the later statement includes the earlier difference: oldest first
        await review.accept_difference(db, actor(user_id), feb.id, "later first")
    with pytest.raises(Conflict):  # a stale screen cannot accept another number
        await review.accept_difference(db, actor(user_id), jan.id, "stale", Decimal("-19.00"))
    with pytest.raises(Invalid):
        await review.accept_difference(db, actor(user_id), jan.id, "  ")
    await review.accept_difference(
        db, actor(user_id), jan.id, "bank fee not in the export", Decimal("-20.00")
    )
    jan, feb = await _batches(db, user_id)
    assert [b.reconciliation for b in (jan, feb)] == ["balanced", "balanced"]
    assert (jan.adjustment_amount, jan.adjustment_reason) == (Decimal("-20.00"), "bank fee not in the export")
    assert feb.adjustment_amount is None
    assert [(r.id, r.status, r.amount) for r in await rows_of(db, account.id)] == before
    await db.refresh(account)
    assert account.reconciled_through == date(2026, 2, 28)
    detail = await imports.get_batch(db, user_id, jan.id)
    assert detail.adjustment_amount == Decimal("-20.00") and detail.report is not None
    assert detail.report.adjustment == Decimal("-20.00")
    audit = (
        await db.execute(select(AuditLog).where(AuditLog.action == "review.accept_difference"))
    ).scalar_one()
    assert audit.entity_id == jan.id and audit.user_id == user_id
    # the accepted difference only covers what it covered: a new change shows again
    await transaction_service.delete_transaction(
        db, user_id, next(r for r in await rows_of(db, account.id) if r.external_ref == "J1").id
    )
    assert (await _batches(db, user_id))[0].reconciliation == "mismatch"


async def test_accept_difference_checks_ownership_and_state(db, user_id):
    await _two_balanced_months(db, user_id)
    jan = (await _batches(db, user_id))[0]
    await ensure_user(db, OTHER_USER)
    with pytest.raises(NotOwnedError):
        await review.accept_difference(db, actor(OTHER_USER), jan.id, "mine now")
    with pytest.raises(Invalid):  # balanced: nothing to accept
        await review.accept_difference(db, actor(user_id), jan.id, "nothing")


async def test_dismiss_clears_a_possible_duplicate_flag_and_is_audited(db, user_id):
    await run_import(
        db,
        user_id,
        camt(
            [entry("2026-03-10", "-12.30", "Example Bakery Zurich", ref="R1")],
            start="2026-03-01",
            end="2026-03-31",
            opening=None,
        ),
    )
    account = await _account(db, user_id)
    await run_import(
        db,
        user_id,
        valiant_csv([("10.03.26", "Zzqx Qwerty Plumbing", "-12.30")]),
        "b.csv",
        account_id=account.id,
        connector_code="valiant_csv",
    )
    flagged = [r for r in await rows_of(db, account.id) if r.review_reason == "possible_duplicate"]
    assert len(flagged) == 2
    queue = await review.get_queue(db, user_id)
    assert "dismiss" in next(i for i in queue.items if i.id == flagged[0].id).actions
    await ensure_user(db, OTHER_USER)
    with pytest.raises(NotOwnedError):
        await review.dismiss_flag(db, actor(OTHER_USER), flagged[0].id)
    await review.dismiss_flag(db, actor(user_id), flagged[0].id)
    await db.refresh(flagged[0])
    assert not flagged[0].needs_review and flagged[0].review_reason is None
    with pytest.raises(Invalid):
        await review.dismiss_flag(db, actor(user_id), flagged[0].id)
    entry_ = (await db.execute(select(AuditLog).where(AuditLog.action == "review.dismiss"))).scalar_one()
    assert entry_.entity_id == flagged[0].id


# --------------------------------------------------------------------------- 3. cross-source without a value date

CAMT_BAKERY = camt(
    [entry("2026-03-10", "-12.30", "Example Bakery Zurich", ref="R1", value="2026-03-12")],
    start="2026-03-01",
    end="2026-03-31",
    opening=None,
)
# the CSV has no Valuta column: its rows have no value date, as in the real exports
CSV_NO_VALUE_DATE = b"Datum;Buchungstext;Betrag\n10.03.26;Kartenzahlung Example Bakery Zurich;-12.30\n"


async def test_a_csv_row_without_a_value_date_matches_the_camt_row(db, user_id):
    await run_import(db, user_id, CAMT_BAKERY, "a.xml")
    account = await _account(db, user_id)
    report = await run_import(
        db, user_id, CSV_NO_VALUE_DATE, "a.csv", account_id=account.id, connector_code="valiant_csv"
    )
    assert report.total("rows_duplicate") == 1 and report.total("rows_inserted") == 0
    assert len(await rows_of(db, account.id)) == 1


async def test_camt_after_a_csv_without_a_value_date_is_not_counted_twice(db, user_id):
    account = await make_account(db, user_id)
    await run_import(
        db, user_id, CSV_NO_VALUE_DATE, "a.csv", account_id=account.id, connector_code="valiant_csv"
    )
    report = await run_import(db, user_id, CAMT_BAKERY, "a.xml")
    assert report.total("rows_duplicate") == 1 and report.total("rows_inserted") == 0
    assert len(await rows_of(db, account.id)) == 1


async def test_two_different_value_dates_are_not_silently_merged(db, user_id):
    await run_import(db, user_id, CAMT_BAKERY, "a.xml")
    account = await _account(db, user_id)
    other = valiant_csv([("10.03.26", "Kartenzahlung Example Bakery Zurich", "-12.30")])  # value date 10.03
    report = await run_import(
        db, user_id, other, "b.csv", account_id=account.id, connector_code="valiant_csv"
    )
    assert report.total("rows_inserted") == 1  # uncertain: inserted and flagged, never dropped
    assert all(r.review_reason == "possible_duplicate" for r in await rows_of(db, account.id))


def test_generic_payment_tokens_are_one_list_of_lowercase_words():
    tokens = dedup.GENERIC_PAYMENT_TOKENS
    assert {"kartenzahlung", "twint", "card", "payment", "debit"} <= tokens
    assert all(t == t.lower() and " " not in t for t in tokens)
    assert dedup.strip_generic_tokens("twint kartenzahlung coop zuerich") == "coop zuerich"
    assert dedup.strip_generic_tokens("card payment debit") == ""


def test_similar_shops_fall_below_the_text_threshold_and_generic_words_do_not_count():
    from app.ingest.matching import strict_similarity_percent as sim

    for one, two in (("coop pronto", "coop city"), ("coop pronto zurich", "coop city zurich")):
        assert (
            sim(dedup.strip_generic_tokens(one), dedup.strip_generic_tokens(two)) < dedup.TEXT_SIMILARITY_MIN
        )
    left = dedup.strip_generic_tokens("kartenzahlung coop zuerich")
    right = dedup.strip_generic_tokens("coop zuerich")
    assert sim(left, right) >= dedup.TEXT_SIMILARITY_MIN
    # stripped of the payment-type words the two texts are the same shop
    assert sim(dedup.strip_generic_tokens("twint coop pronto"), "coop pronto") == 100


async def test_coop_pronto_and_coop_city_on_one_day_are_flagged_not_merged(db, user_id):
    camt_file = camt(
        [entry("2026-03-10", "-9.90", "Coop Pronto Zurich", ref="R1")],
        start="2026-03-01",
        end="2026-03-31",
        opening=None,
    )
    await run_import(db, user_id, camt_file, "a.xml")
    account = await _account(db, user_id)
    csv = valiant_csv([("10.03.26", "Kartenzahlung Coop City Zurich", "-9.90")])
    report = await run_import(db, user_id, csv, "a.csv", account_id=account.id, connector_code="valiant_csv")
    assert report.total("rows_inserted") == 1 and report.total("rows_duplicate") == 0
    rows = await rows_of(db, account.id)
    assert len(rows) == 2 and all(r.review_reason == "possible_duplicate" for r in rows)


async def test_the_cross_source_warning_survives_next_to_the_statements_own(db, user_id):
    await run_import(db, user_id, CAMT_BAKERY, "a.xml")
    account = await _account(db, user_id)
    report = await run_import(
        db, user_id, CSV_NO_VALUE_DATE, "a.csv", account_id=account.id, connector_code="valiant_csv"
    )
    assert any("already imported from another source" in w for w in report.statements[0].warnings)


# --------------------------------------------------------------------------- 4. deleted and restored rows


async def test_a_deleted_row_is_not_re_inserted_by_another_source(db, user_id):
    await run_import(db, user_id, CAMT_BAKERY, "a.xml")
    account = await _account(db, user_id)
    (row,) = await rows_of(db, account.id)
    await transaction_service.delete_transaction(db, user_id, row.id)
    report = await run_import(
        db, user_id, CSV_NO_VALUE_DATE, "a.csv", account_id=account.id, connector_code="valiant_csv"
    )
    assert report.total("rows_duplicate") == 1 and report.total("rows_inserted") == 0
    rows = await rows_of(db, account.id)
    assert [r.status for r in rows] == ["void"]


async def test_restoring_next_to_a_live_twin_is_refused_or_flags_both(db, user_id):
    await run_import(db, user_id, CAMT_BAKERY, "a.xml")
    account = await _account(db, user_id)
    (first,) = await rows_of(db, account.id)
    twin = Transaction(
        user_id=user_id,
        account_id=account.id,
        status="booked",
        date=first.date,
        booking_date=first.booking_date,
        amount=first.amount,
        currency="CHF",
        description="Kartenzahlung Example Bakery Zurich",
        merchant="Example Bakery",
        source="manual",
    )
    db.add(twin)
    await db.flush()
    await transaction_service.delete_transaction(db, user_id, first.id)
    with pytest.raises(Conflict) as caught:
        await review.restore_transaction(db, user_id, first.id)
    assert twin.id in caught.value.message
    await db.refresh(first)
    assert first.status == "void"
    await review.restore_transaction(db, user_id, first.id, confirm_duplicate=True)
    await _refresh(db, first, twin)
    assert first.status == "booked"
    assert {first.review_reason, twin.review_reason} == {"possible_duplicate"} and first.needs_review


async def test_restoring_a_voided_pending_row_next_to_its_booked_row_is_refused(db, user_id):
    account = await make_account(db, user_id)
    pending = await add_pending(
        db, user_id, account.id, date(2026, 3, 3), "-12.30", merchant="Example Bakery"
    )
    expire.void_not_in_statement(pending)
    booked = Transaction(
        user_id=user_id,
        account_id=account.id,
        status="booked",
        date=date(2026, 3, 5),
        booking_date=date(2026, 3, 5),
        amount=Decimal("-12.30"),
        currency="CHF",
        description="Example Bakery Zurich",
        merchant="Example Bakery",
        source="valiant_camt053",
    )
    db.add(booked)
    await db.flush()
    with pytest.raises(Conflict):
        await review.restore_transaction(db, user_id, pending.id)
    # a different amount is no twin
    booked.amount = Decimal("-5.00")
    await db.flush()
    restored = await review.restore_transaction(db, user_id, pending.id)
    assert restored.status == "pending" and restored.pending_expires_at is not None


async def _voided_edited_pending_with_a_booked_row(db, user_id):
    """March is balanced (February confirms it); the user's edited pending row was not in it, but the
    statement holds one booked line for the same payment (a week later than the notification)."""
    feb = camt(
        [entry("2026-02-10", "-5.00", "Earlier", ref="F1")],
        start="2026-02-01",
        end="2026-02-28",
        opening="105.00",
    )
    await run_import(db, user_id, feb, "feb.xml")
    account = await _account(db, user_id)
    cat = Category(user_id=user_id, name="Treats", type="expense")
    db.add(cat)
    await db.flush()
    edited = await add_pending(
        db,
        user_id,
        account.id,
        date(2026, 3, 3),
        "-12.30",
        merchant="Example Bakery",
        notes="birthday cake",
        notes_source="user",
        category_id=cat.id,
        category_source="user",
    )
    march = month(
        "2026-03-01",
        "2026-03-31",
        "100.00",
        [entry("2026-03-10", "-12.30", "Example Bakery Zurich", ref="R1")],
    )
    await run_import(db, user_id, march, "march.xml")
    await db.refresh(edited)
    return account, edited, cat


async def test_notes_and_category_can_move_onto_the_booked_row(db, user_id):
    account, edited, cat = await _voided_edited_pending_with_a_booked_row(db, user_id)
    assert (edited.status, edited.void_reason, edited.needs_review) == ("void", "not_in_statement", True)
    queue = await review.get_queue(db, user_id)
    assert {"restore", "move_to_booked"} <= set(next(i for i in queue.items if i.id == edited.id).actions)
    voided, booked = await review.move_to_booked(db, actor(user_id), edited.id)
    assert booked.status == "booked" and booked.external_ref == "R1"
    assert booked.notes == "birthday cake" and booked.notes_source == "user"
    assert (booked.category_id, booked.category_source) == (cat.id, "user")
    assert not voided.needs_review and voided.status == "void"
    assert (await db.execute(select(AuditLog).where(AuditLog.action == "review.move_to_booked"))).scalar_one()
    with pytest.raises(Invalid):  # nothing left to move onto a row that is not void
        await review.move_to_booked(db, actor(user_id), booked.id)


async def test_move_needs_exactly_one_booked_candidate(db, user_id):
    account, edited, _ = await _voided_edited_pending_with_a_booked_row(db, user_id)
    (booked,) = [r for r in await rows_of(db, account.id, status="booked") if r.external_ref == "R1"]
    twin = Transaction(
        user_id=user_id,
        account_id=account.id,
        status="booked",
        date=booked.date,
        booking_date=booked.booking_date,
        amount=booked.amount,
        currency="CHF",
        description="Example Bakery Zurich",
        merchant="Example Bakery",
        source="manual",
    )
    db.add(twin)
    await db.flush()
    with pytest.raises(Invalid, match="More than one"):
        await review.move_to_booked(db, actor(user_id), edited.id)
    twin.amount = Decimal("-1.00")
    booked.amount = Decimal("-1.00")
    await db.flush()
    with pytest.raises(Invalid, match="No booked"):
        await review.move_to_booked(db, actor(user_id), edited.id)


# --------------------------------------------------------------------------- 5. manual anchor


async def test_a_manual_anchor_is_never_overwritten_and_a_contradiction_is_a_mismatch(db, user_id):
    account = await make_account(db, user_id, iban="CH0000000000000000000")
    # set by a person, dated AFTER the statement starts: date arithmetic would have replaced it
    account.opening_balance = Decimal("1000.00")
    account.opening_balance_date = date(2026, 3, 15)
    account.opening_balance_source = "manual"
    await db.flush()
    march = month("2026-03-01", "2026-03-31", "500.00", [entry("2026-03-10", "-12.30", "Bakery", ref="R1")])
    report = await run_import(db, user_id, march, "march.xml")
    await db.refresh(account)
    assert (account.opening_balance, account.opening_balance_source) == (Decimal("1000.00"), "manual")
    statement = report.statements[0]
    assert statement.reconciliation == "mismatch" and statement.reconciliation_diff == Decimal("-500.00")


async def test_a_manual_anchor_that_agrees_confirms_a_lone_statement(db, user_id):
    account = await make_account(db, user_id, opening_balance=Decimal("100.00"))
    assert account.opening_balance_source == "manual"  # given without a source: a person set it
    march = month("2026-03-01", "2026-03-31", "100.00", [entry("2026-03-10", "-12.30", "Bakery", ref="R1")])
    report = await run_import(db, user_id, march, "march.xml")
    assert report.statements[0].reconciliation == "balanced"


async def test_a_derived_anchor_follows_the_earliest_statement_and_says_so(db, user_id):
    march = month("2026-03-01", "2026-03-31", "100.00", [entry("2026-03-10", "-12.30", "Bakery", ref="R1")])
    await run_import(db, user_id, march, "march.xml")
    account = await _account(db, user_id)
    assert (account.opening_balance, account.opening_balance_source) == (Decimal("100.00"), "derived")
    feb = camt(
        [entry("2026-02-10", "-5.00", "Earlier", ref="F1")],
        start="2026-02-01",
        end="2026-02-28",
        opening="105.00",
    )
    await run_import(db, user_id, feb, "feb.xml")
    await db.refresh(account)
    assert (account.opening_balance, account.opening_balance_source) == (Decimal("105.00"), "derived")


async def test_setting_the_balance_by_hand_makes_the_anchor_manual(db, user_id):
    march = month("2026-03-01", "2026-03-31", "100.00", [entry("2026-03-10", "-12.30", "Bakery", ref="R1")])
    await run_import(db, user_id, march, "march.xml")
    account = await _account(db, user_id)
    await accounts.set_account_balance(db, user_id, account.id, Decimal("250.00"))
    await db.refresh(account)
    assert account.opening_balance_source == "manual"
    april = month(
        "2026-04-01", "2026-04-30", "87.70", [entry("2026-04-05", "-5.00", "Kiosk", ref="R2")], "S2"
    )
    await run_import(db, user_id, april, "april.xml")
    await db.refresh(account)
    assert account.opening_balance_source == "manual"
    assert account.opening_balance == Decimal("262.30")  # 250.00 minus the booked -12.30


# --------------------------------------------------------------------------- 7. swap after authority voided the competitor


@pytest.mark.parametrize("merged_is_the_edited_one", [False, True])
async def test_swap_leaves_the_other_row_voided_when_a_statement_already_voided_the_competitor(
    db, user_id, merged_is_the_edited_one
):
    feb = camt(
        [entry("2026-02-10", "-5.00", "Earlier", ref="F1")],
        start="2026-02-01",
        end="2026-02-28",
        opening="105.00",
    )
    await run_import(db, user_id, feb, "feb.xml")
    account = await _account(db, user_id)
    plain = dict(merchant_raw="Alpha")
    edited = dict(
        merchant_raw="Alpha", notes="mine", notes_source="user"
    )  # same text: creation order decides
    first, second = (edited, plain) if merged_is_the_edited_one else (plain, edited)
    a_row = await add_pending(
        db, user_id, account.id, date(2026, 3, 9), "-20.00", **first
    )  # created first: wins
    b_row = await add_pending(db, user_id, account.id, date(2026, 3, 9), "-20.00", **second)
    march = month("2026-03-01", "2026-03-31", "100.00", [entry("2026-03-10", "-20.00", "Shop", ref="R1")])
    await run_import(db, user_id, march, "march.xml")
    await _refresh(db, a_row, b_row)
    assert a_row.status == "booked" and (b_row.status, b_row.void_reason) == ("void", "not_in_statement")
    await review.swap_match(db, user_id, a_row.id)
    await _refresh(db, a_row, b_row)
    assert b_row.status == "booked" and b_row.external_ref == "R1" and not b_row.needs_review
    assert (a_row.status, a_row.void_reason, a_row.pending_expires_at) == ("void", "not_in_statement", None)
    assert a_row.needs_review is merged_is_the_edited_one  # false unless a person edited it
    assert a_row.review_reason == ("not_in_statement" if merged_is_the_edited_one else None)
    assert await accounts.booked_balance(db, user_id, account) == Decimal("80.00")
    # only the one booked row counts: nothing is pending forever
    assert [r.status for r in await rows_of(db, account.id, status="pending")] == []


# --------------------------------------------------------------------------- 8. independence of anchors


def _stmt(n: int, opening: str, amount: str, start: str, end: str):
    return month(start, end, opening, [entry(start[:8] + "10", amount, f"Payment {n}", ref=f"M{n}")], f"S{n}")


GAP_SET = [  # Jan and Feb are continuous; May skips March and April
    _stmt(1, "1000.00", "-100.00", "2026-01-01", "2026-01-31"),
    _stmt(2, "900.00", "-40.00", "2026-02-01", "2026-02-28"),
    _stmt(3, "860.00", "-10.00", "2026-05-01", "2026-05-31"),
]
BREAK_SET = [  # February opens with 900 but January closed with 900; March opens 700 against 860
    _stmt(1, "1000.00", "-100.00", "2026-01-01", "2026-01-31"),
    _stmt(2, "900.00", "-40.00", "2026-02-01", "2026-02-28"),
    _stmt(3, "700.00", "-10.00", "2026-03-01", "2026-03-31"),
]


async def _statuses_after(db, owner_id, files, order):
    for n in order:
        await run_import(db, owner_id, files[n], f"m{n}.xml")
    account = await _account(db, owner_id)
    return (
        [(b.reconciliation, b.reconciliation_diff) for b in await _batches(db, owner_id)],
        account.reconciled_through,
    )


UNRELATED_SET = [  # January stands alone: March does not touch it, and April only continues March
    _stmt(1, "1000.00", "-100.00", "2026-01-01", "2026-01-31"),
    _stmt(2, "900.00", "-40.00", "2026-03-01", "2026-03-31"),
    _stmt(3, "860.00", "-10.00", "2026-04-01", "2026-04-30"),
]


@pytest.mark.parametrize(
    "files, expected",
    [
        (GAP_SET, ["balanced", "balanced", "gap"]),
        (BREAK_SET, None),
        (UNRELATED_SET, ["unverified", "gap", "balanced"]),
    ],
)
async def test_statuses_do_not_depend_on_the_import_order(db, files, expected):
    results = []
    for index, order in enumerate(itertools.permutations([0, 1, 2])):
        owner = await ensure_user(db, f"00000000-0000-4000-8000-0000000001{index:02d}")
        results.append(await _statuses_after(db, owner.id, files, order))
    assert all(r == results[0] for r in results), results
    if expected is not None:
        assert [status for status, _ in results[0][0]] == expected


async def test_a_statement_elsewhere_in_time_does_not_make_one_balanced(db, user_id):
    january = _stmt(1, "1000.00", "-100.00", "2026-01-01", "2026-01-31")
    june = _stmt(3, "300.00", "-10.00", "2026-06-01", "2026-06-30")
    await run_import(db, user_id, june, "june.xml")
    report = await run_import(db, user_id, january, "jan.xml")
    assert report.statements[0].reconciliation == "unverified"
    assert [b.reconciliation for b in await _batches(db, user_id)] == ["unverified", "gap"]
    assert (await _account(db, user_id)).reconciled_through is None


async def test_the_report_carries_the_status_after_the_chain_refresh(db, user_id):
    second = _stmt(2, "900.00", "-40.00", "2026-02-01", "2026-02-28")
    first = _stmt(1, "1000.00", "-100.00", "2026-01-01", "2026-01-31")
    r2 = await run_import(db, user_id, second, "feb.xml")
    assert r2.statements[0].reconciliation == "unverified"
    r1 = await run_import(db, user_id, first, "jan.xml")
    assert r1.statements[0].reconciliation == "balanced"  # confirmed by its successor
    stored = (await imports.get_batch(db, user_id, r1.statements[0].batch_id or "")).report
    assert stored is not None and stored.reconciliation == "balanced"
    assert [b.reconciliation for b in await _batches(db, user_id)] == ["balanced", "balanced"]


# --------------------------------------------------------------------------- 9. locks
#
# Two kinds of proof. Where the test's own connection holds no lock yet (rows built by hand), another
# connection takes the account's advisory lock and the action must wait for it (`lock_timeout`
# turns the wait into an error). Where the setup already imported through the pipeline (which holds
# the lock for the rest of the test transaction), a spy records that the action asked for the lock
# BEFORE the row it changes was touched.


def _key(account_id: str) -> str:
    return f"import-account:{account_id}"


async def _expect_blocked(db, engine, account_id: str, call) -> None:
    await db.execute(text("SET LOCAL lock_timeout = '300ms'"))
    other = await engine.connect()
    await other.execute(text("SELECT pg_advisory_lock(hashtextextended(:k, 0))"), {"k": _key(account_id)})
    try:
        with pytest.raises(DBAPIError, match="lock"):
            await call()
    finally:
        await other.execute(
            text("SELECT pg_advisory_unlock(hashtextextended(:k, 0))"), {"k": _key(account_id)}
        )
        await other.close()


def _spy_on_locks(db, monkeypatch, row_id: str | None = None) -> list[tuple[str, str | None]]:
    """`(account id, the row's stored status at that moment)` for every lock asked for."""
    calls: list[tuple[str, str | None]] = []
    original = batches.lock_account

    async def spy(db_, account_id):
        status = None
        if row_id is not None:
            status = (
                await db_.execute(select(Transaction.status).where(Transaction.id == row_id))
            ).scalar_one()
        calls.append((account_id, status))
        await original(db_, account_id)

    monkeypatch.setattr(batches, "lock_account", spy)
    return calls


async def test_delete_takes_the_account_lock(db, engine, user_id):
    account = await make_account(db, user_id)
    row = await add_pending(db, user_id, account.id, date(2026, 3, 1), "-5.00")
    await _expect_blocked(
        db, engine, account.id, lambda: transaction_service.delete_transaction(db, user_id, row.id)
    )


async def test_bulk_delete_takes_the_account_lock(db, engine, user_id):
    account = await make_account(db, user_id)
    row = await add_pending(db, user_id, account.id, date(2026, 3, 1), "-5.00")
    await _expect_blocked(
        db, engine, account.id, lambda: transaction_service.bulk_delete_transactions(db, user_id, [row.id])
    )


async def test_manual_create_takes_the_account_lock(db, engine, user_id):
    account = await make_account(db, user_id)
    body = TransactionCreate(account_id=account.id, date=date(2026, 1, 20), merchant="Cash", amount="-4.00")
    await _expect_blocked(
        db, engine, account.id, lambda: transaction_service.create_transaction(db, user_id, body)
    )


async def test_restore_takes_the_account_lock(db, engine, user_id):
    account = await make_account(db, user_id)
    row = await add_pending(db, user_id, account.id, date(2026, 3, 1), "-5.00")
    expire.void_not_in_statement(row)
    await db.flush()
    await _expect_blocked(db, engine, account.id, lambda: review.restore_transaction(db, user_id, row.id))


async def test_dismiss_takes_the_account_lock(db, engine, user_id):
    account = await make_account(db, user_id)
    row = await add_pending(db, user_id, account.id, date(2026, 3, 1), "-5.00")
    row.needs_review, row.review_reason = True, "possible_duplicate"
    await db.flush()
    await _expect_blocked(db, engine, account.id, lambda: review.dismiss_flag(db, actor(user_id), row.id))


async def test_expiry_takes_the_account_lock(db, engine, user_id):
    account = await make_account(db, user_id)
    await add_pending(
        db,
        user_id,
        account.id,
        date(2026, 3, 1),
        "-5.00",
        pending_expires_at=clock.utcnow() - timedelta(days=1),
    )
    await _expect_blocked(db, engine, account.id, lambda: expire.expire_pending(db))


async def test_swap_asks_for_the_lock_before_changing_anything(db, user_id, monkeypatch):
    account = await make_account(db, user_id)
    await add_pending(db, user_id, account.id, date(2026, 3, 9), "-20.00", merchant_raw="Alpha")
    await add_pending(
        db,
        user_id,
        account.id,
        date(2026, 3, 9),
        "-20.00",
        merchant_raw="Beta",
        notes="m",
        notes_source="user",
    )
    await run_import(
        db,
        user_id,
        camt(
            [entry("2026-03-10", "-20.00", "Shop", ref="R1")],
            start="2026-03-01",
            end="2026-03-31",
            opening=None,
        ),
    )
    merged = next(r for r in await rows_of(db, account.id) if r.status == "booked")
    calls = _spy_on_locks(db, monkeypatch, merged.id)
    await review.swap_match(db, user_id, merged.id)
    assert calls and calls[0] == (account.id, "booked")  # asked first, while the row was still merged


async def test_accept_difference_asks_for_the_lock_first(db, user_id, monkeypatch):
    account = await _two_balanced_months(db, user_id)
    row = (await rows_of(db, account.id))[0]
    await transaction_service.delete_transaction(db, user_id, row.id)
    jan = (await _batches(db, user_id))[0]
    calls = _spy_on_locks(db, monkeypatch)
    await review.accept_difference(db, actor(user_id), jan.id, "why")
    assert calls and calls[0][0] == account.id


async def test_move_to_booked_asks_for_the_lock_first(db, user_id, monkeypatch):
    account, edited, _ = await _voided_edited_pending_with_a_booked_row(db, user_id)
    calls = _spy_on_locks(db, monkeypatch)
    await review.move_to_booked(db, actor(user_id), edited.id)
    assert calls and calls[0][0] == account.id


async def test_every_ledger_action_asks_for_the_lock_before_the_row_changes(db, user_id, monkeypatch):
    account = await _two_balanced_months(db, user_id)
    row = (await rows_of(db, account.id))[0]
    calls = _spy_on_locks(db, monkeypatch, row.id)
    await transaction_service.delete_transaction(db, user_id, row.id)
    assert calls[0] == (account.id, "booked")  # not yet void when the lock was asked for
    calls.clear()
    await review.restore_transaction(db, user_id, row.id)
    assert calls[0] == (account.id, "void")


async def test_locks_are_taken_in_sorted_account_order(db, user_id, monkeypatch):
    mine = [await make_account(db, user_id, name=f"A{i}", iban=None) for i in range(3)]
    rows = [await add_pending(db, user_id, a.id, date(2026, 3, 1), "-5.00") for a in mine]
    for row in rows:
        row.pending_expires_at = clock.utcnow() - timedelta(days=1)
    await db.flush()
    taken: list[str] = []
    original = batches.lock_account

    async def spy(db_, account_id):
        taken.append(account_id)
        await original(db_, account_id)

    monkeypatch.setattr(batches, "lock_account", spy)
    await expire.expire_pending(db)
    assert taken == sorted(a.id for a in mine)
    taken.clear()
    await transaction_service.bulk_delete_transactions(db, user_id, [r.id for r in reversed(rows)])
    assert taken[:3] == sorted(a.id for a in mine)  # all locks first, sorted (settle's hooks re-enter later)
    assert set(taken) == {a.id for a in mine}


async def test_a_reread_under_the_lock_sees_a_row_an_import_just_merged(db, user_id):
    """The row is read AFTER the lock: a restore of a row that is no longer void is refused."""
    account = await make_account(db, user_id)
    row = await add_pending(db, user_id, account.id, date(2026, 3, 1), "-5.00")
    row.status = "void"
    await db.flush()
    await db.execute(
        Transaction.__table__.update()
        .where(Transaction.id == row.id)
        .values(status="booked", booking_date=date(2026, 3, 1))
    )
    with pytest.raises(Invalid):
        await review.restore_transaction(db, user_id, row.id)


# --------------------------------------------------------------------------- 10. merge log completeness


async def test_merge_then_split_gives_back_an_identical_row(db, user_id):
    from app.services import rules as rules_service

    account = await make_account(db, user_id)
    cat = Category(user_id=user_id, name="Shops", type="expense")
    db.add(cat)
    await db.flush()
    await rules_service.create_rule(
        db, user_id, match_field="description", match_type="contains", pattern="shop", category_id=cat.id
    )
    plain = await add_pending(
        db, user_id, account.id, date(2026, 3, 9), "-20.00", merchant="Pending", merchant_raw="Alpha"
    )
    note = Notification(
        user_id=user_id,
        account_id=account.id,
        source="valiant_mail",
        external_id="n1",
        event_at=clock.utcnow(),
        received_at=clock.utcnow(),
        status="pending_created",
        transaction_id=plain.id,
        parser_version=1,
    )
    db.add(note)
    edited = await add_pending(
        db,
        user_id,
        account.id,
        date(2026, 3, 9),
        "-20.00",
        merchant_raw="Beta",
        notes="mine",
        notes_source="user",
    )
    await db.flush()
    columns = [c.key for c in Transaction.__table__.columns if c.key not in ("updated_at", "merge_log")]
    before = {k: getattr(plain, k) for k in columns}
    await run_import(
        db,
        user_id,
        camt(
            [entry("2026-03-10", "-20.00", "Shop", ref="R1")],
            start="2026-03-01",
            end="2026-03-31",
            opening=None,
        ),
    )
    await _refresh(db, plain, edited, note)
    assert plain.status == "booked" and plain.category_id == cat.id and note.status == "matched"
    assert plain.merchant != "Pending"  # the categorization step changed the display name
    await review.swap_match(db, user_id, plain.id)
    await _refresh(db, plain, edited, note)
    assert {k: getattr(plain, k) for k in columns} == before
    assert note.status == "pending_created"
    assert edited.status == "booked" and edited.external_ref == "R1"
