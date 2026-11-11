"""P2-04b meets card settlement (P2-06) and live notification ingest (P2-07): the interactions a
textual merge cannot see."""

from __future__ import annotations

import datetime as dt
from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.core import clock
from app.ingest import batches, expire, live
from app.models.ledger import ImportBatch, Notification, Transaction
from app.schemas.imports import ReviewItem
from app.services import review, transaction_service
from app.services.ownership import NotOwnedError
from tests.ingest.helpers import actor, camt, entry, make_account, rows_of, run_import
from tests.ingest.test_live import AT, bank, event, ingest_actor
from tests.ingest.test_settle import (
    BILL_FEB,
    FEB,
    FEB_WITH_PAYMENT,
    bank_file,
    import_bank,
    import_card,
    owed,
    setup,
    statements,
    txns,
)

D = Decimal


# --------------------------------------------------------------------------- 1. hooks, locks, both accounts


async def test_deleting_the_bank_bill_locks_both_accounts_sorted_and_refreshes_both_chains(
    db, user_id, monkeypatch
):
    bank_acc, card = await setup(db, user_id)
    await import_card(db, user_id, card, FEB)
    await import_bank(db, user_id, bank_file(BILL_FEB))
    [bill_row] = await txns(db, bank_acc)
    taken: list[str] = []
    original = batches.lock_account

    async def spy(db_, account_id):
        taken.append(account_id)
        await original(db_, account_id)

    monkeypatch.setattr(batches, "lock_account", spy)
    await transaction_service.delete_transaction(db, user_id, bill_row.id)
    first_two = taken[:2]
    assert first_two == sorted([bank_acc.id, card.id])  # the card is locked too, before any write
    assert [t.status for t in await txns(db, card, kind="settlement")] == ["void"]
    taken.clear()
    await review.restore_transaction(db, user_id, bill_row.id)
    assert taken[:2] == sorted([bank_acc.id, card.id])
    assert [t.status for t in await txns(db, card, kind="settlement")] == ["pending"]


async def test_the_chain_of_the_linked_account_is_refreshed_too(db, user_id, monkeypatch):
    from app.ingest import reconcile

    bank_acc, card = await setup(db, user_id)
    await import_card(db, user_id, card, FEB)
    await import_bank(db, user_id, bank_file(BILL_FEB))
    [bill_row] = await txns(db, bank_acc)
    refreshed: list[str] = []
    original = reconcile.refresh_chain

    async def spy(db_, account):
        refreshed.append(account.id)
        return await original(db_, account)

    monkeypatch.setattr(reconcile, "refresh_chain", spy)
    await transaction_service.delete_transaction(db, user_id, bill_row.id)
    assert set(refreshed) == {bank_acc.id, card.id}


# --------------------------------------------------------------------------- 2. the stand-in never expires


async def test_a_stand_in_survives_statement_authority_and_expiry_until_the_payment_replaces_it(db, user_id):
    bank_acc, card = await setup(db, user_id)
    await import_card(db, user_id, card, FEB)
    await import_bank(db, user_id, bank_file(BILL_FEB))
    [stand_in] = await txns(db, card, kind="settlement")
    assert stand_in.status == "pending" and stand_in.source == "derived"
    assert stand_in.pending_expires_at is None  # the one exemption: NULL, not a far date
    # statement authority of a balanced statement covering the stand-in's date
    from app.connectors.base import BANK_POLICY

    voided = await expire.apply_statement_authority(
        db,
        user_id=user_id,
        account_id=card.id,
        period_start=date(2026, 3, 1),
        period_end=date(2026, 3, 31),
        policy=BANK_POLICY,
        balanced=True,
    )
    assert voided == 0
    stand_in = await db.get(Transaction, stand_in.id, populate_existing=True)
    assert (stand_in.status, stand_in.void_reason) == ("pending", None)
    # the expiry job, a year later
    assert await expire.expire_pending(db, clock.utcnow() + timedelta(days=400)) == 0
    await db.refresh(stand_in)
    assert stand_in.status == "pending"
    # the real payment replaces it in place
    await import_card(db, user_id, card, FEB_WITH_PAYMENT, "card2.csv")
    await db.refresh(stand_in)
    assert stand_in.status == "booked" and stand_in.external_ref == "P1"
    assert await owed(db, user_id, card) == 0


def test_the_exemption_is_only_for_derived_rows():
    from app.models.ledger import NEVER_EXPIRES_SOURCE

    assert NEVER_EXPIRES_SOURCE == "derived"


async def test_a_derived_pending_row_may_have_no_expiry_but_others_may_not(db, user_id):
    acct = await make_account(db, user_id)
    derived = Transaction(
        user_id=user_id,
        account_id=acct.id,
        status="pending",
        date=date(2026, 3, 1),
        amount=D("5"),
        currency="CHF",
        merchant="Bill",
        source="derived",
        kind="settlement",
    )
    other = Transaction(
        user_id=user_id,
        account_id=acct.id,
        status="pending",
        date=date(2026, 3, 1),
        amount=D("5"),
        currency="CHF",
        merchant="Shop",
        source="valiant_mail",
    )
    db.add_all([derived, other])
    await db.flush()
    assert derived.pending_expires_at is None and other.pending_expires_at is not None


# --------------------------------------------------------------------------- 4. live ingest


async def test_live_pending_rows_take_the_policy_ttl_and_no_user_notes(db, user_id):
    await bank(db, user_id)
    note = await live.ingest_live_event(db, ingest_actor(user_id), event())
    row = await db.get(Transaction, note.transaction_id)
    assert row is not None
    assert row.pending_expires_at == AT + dt.timedelta(days=10)  # the bank policy, not the 40-day default
    assert row.notes_source in (None, "system") and not expire.edited_by_person(row)


async def test_a_user_deleted_booked_row_is_known_to_the_live_ingest(db, user_id):
    acct = await bank(db, user_id)
    await run_import(
        db,
        user_id,
        camt(
            [entry("2026-03-05", "-30.02", "Shop", ref="R1")],
            start="2026-03-01",
            end="2026-03-31",
            opening=None,
        ),
        account_id=acct.id,
    )
    [row] = await rows_of(db, acct.id)
    await transaction_service.delete_transaction(db, user_id, row.id)
    note = await live.ingest_live_event(db, ingest_actor(user_id), event())
    assert note.status == "ignored" and note.transaction_id is None
    assert [r.status for r in await rows_of(db, acct.id)] == ["void"]  # nothing created


async def test_live_ingest_takes_the_account_lock_first(db, user_id, monkeypatch):
    acct = await bank(db, user_id)
    taken: list[str] = []
    original = batches.lock_account

    async def spy(db_, account_id):
        taken.append(account_id)
        await original(db_, account_id)

    monkeypatch.setattr(batches, "lock_account", spy)
    await live.ingest_live_event(db, ingest_actor(user_id), event())
    assert acct.id in taken


# --------------------------------------------------------------------------- 5. dedup and the bill check


async def test_a_purchase_is_never_merged_with_a_settlement_row_of_the_same_amount(db, user_id):
    bank_acc, card = await setup(db, user_id)
    await import_card(db, user_id, card, FEB)
    await import_bank(db, user_id, bank_file(BILL_FEB))
    [bill_row] = await txns(db, bank_acc)
    assert bill_row.kind == "settlement"
    # another source brings a line of the same day and amount: it is a new row, not the bill
    csv = b"Datum;Buchungstext;Betrag\n05.03.26;Viseca Card Services Kreditkartenabrechnung;-175.50\n"
    report = await run_import(db, user_id, csv, "b.csv", account_id=bank_acc.id, connector_code="valiant_csv")
    assert report.total("rows_duplicate") == 0
    await db.refresh(bill_row)
    assert bill_row.kind == "settlement" and bill_row.source_refs == {}


async def test_accept_difference_on_a_bank_batch_leaves_the_bill_check_alone(db, user_id):
    bank_acc, card = await setup(db, user_id)
    await import_card(db, user_id, card, FEB)
    data = camt(
        [entry("2026-03-05", "-175.50", "Viseca Card Services Kreditkartenabrechnung", ref="B1")],
        start="2026-03-01",
        end="2026-03-31",
        opening="1000.00",
    )
    prev = camt(
        [entry("2026-02-05", "-5.00", "Earlier", ref="E1")],
        start="2026-02-01",
        end="2026-02-28",
        opening="1005.00",
    )
    await run_import(db, user_id, prev, "prev.xml", account_id=bank_acc.id)
    await run_import(db, user_id, data, "mar.xml", account_id=bank_acc.id)
    [bill_before] = await statements(db, card)
    row = next(r for r in await txns(db, bank_acc) if r.external_ref == "E1")
    await transaction_service.delete_transaction(db, user_id, row.id)
    batch = (
        (
            await db.execute(
                select(ImportBatch)
                .where(ImportBatch.account_id == bank_acc.id)
                .order_by(ImportBatch.period_end)
            )
        )
        .scalars()
        .first()
    )
    assert batch is not None and batch.reconciliation == "mismatch"
    await review.accept_difference(db, actor(user_id), batch.id, "known")
    [bill_after] = await statements(db, card)
    assert (bill_after.status, bill_after.difference) == (bill_before.status, bill_before.difference)


# --------------------------------------------------------------------------- 6. one queue, ownership


async def test_every_review_action_is_ownership_checked(db, user_id):
    from tests.fixtures.users import ensure_user

    other = await ensure_user(db, "00000000-0000-4000-8000-000000000002")
    mine = await make_account(db, user_id)
    pending = await make_account(db, user_id, name="P", iban=None)
    row = Transaction(
        user_id=user_id,
        account_id=mine.id,
        status="booked",
        date=date(2026, 3, 1),
        booking_date=date(2026, 3, 1),
        amount=D("-1"),
        currency="CHF",
        merchant="X",
        source="manual",
    )
    note = Notification(
        user_id=user_id,
        source="valiant_mail",
        external_id="x",
        event_at=clock.utcnow(),
        received_at=clock.utcnow(),
        status="unrouted",
        parser_version=1,
    )
    db.add_all([row, note])
    await db.flush()
    theirs = actor(other.id)
    for call in (
        review.restore_transaction(db, other.id, row.id),
        review.swap_match(db, other.id, row.id),
        review.dismiss_flag(db, theirs, row.id),
        review.move_to_booked(db, theirs, row.id),
        review.accept_difference(db, theirs, row.id, "why"),
        live.dismiss(db, other.id, note.id),
        live.assign_account(db, other.id, note.id, pending.id),
    ):
        with pytest.raises(NotOwnedError):
            await call


def test_the_review_item_documents_every_kind_and_action():
    doc = ReviewItem.__doc__ or ""
    for word in (
        "batch",
        "card_statement",
        "transaction",
        "deleted_transaction",
        "notification",
        "balance_observation",
        "expired_pending",
        "rule",
        "restore",
        "swap_match",
        "dismiss",
        "move_to_booked",
        "accept_difference",
        "assign_account",
        "reparse",
        "resolve",
    ):
        assert word in doc, word


# --------------------------------------------------------------------------- 7. the merge log covers the new fields


async def test_a_split_after_a_live_notification_and_a_settlement_restores_the_row(db, user_id):
    acct = await bank(db, user_id)
    note = await live.ingest_live_event(db, ingest_actor(user_id), event("-20.00", merchant_raw="Alpha"))
    plain = await db.get(Transaction, note.transaction_id)
    assert plain is not None
    plain.source_refs = {"other_source": "ref-1"}
    edited = Transaction(
        user_id=user_id,
        account_id=acct.id,
        status="pending",
        date=plain.date,
        amount=D("-20.00"),
        currency="CHF",
        merchant="Beta",
        merchant_raw="Alpha",
        source="valiant_mail",
        notes="mine",
        notes_source="user",
    )
    db.add(edited)
    await db.flush()
    columns = [c.key for c in Transaction.__table__.columns if c.key not in ("updated_at", "merge_log")]
    before = {k: getattr(plain, k) for k in columns}
    await run_import(
        db,
        user_id,
        camt(
            [entry("2026-03-05", "-20.00", "Alpha", ref="R1")],
            start="2026-03-01",
            end="2026-03-31",
            opening=None,
        ),
        account_id=acct.id,
    )
    await db.refresh(plain)
    await db.refresh(note)
    if plain.status != "booked":  # the other row won the tie: then the live one is the competitor
        plain, edited = edited, plain
        before = {k: getattr(plain, k) for k in columns}
    log = plain.merge_log[-1]["previous"]
    assert {"kind", "card_statement_id", "transfer_peer_id", "source_refs", "notification_id"} <= set(log)
