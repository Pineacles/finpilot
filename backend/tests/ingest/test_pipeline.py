"""`ingest_statement_file`: one statement becomes ledger rows exactly once (plan C.3, B.3)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import func, select

from app.core.errors import Invalid
from app.ingest.pipeline import ingest_statement_file
from app.models.account import Account
from app.models.categorization import Category
from app.models.enums import ActorKind
from app.models.ledger import ImportBatch, Notification, Transaction
from app.services.ownership import NotOwnedError
from tests.fixtures.users import ensure_user
from tests.ingest.helpers import (
    IBAN,
    OTHER_IBAN,
    actor,
    add_pending,
    camt,
    camt_file,
    entry,
    make_account,
    rows_of,
    run_import,
    stmt,
    valiant_csv,
)

OTHER_USER = "00000000-0000-4000-8000-000000000002"


async def count(db, model, **where) -> int:
    q = select(func.count()).select_from(model)
    for key, value in where.items():
        q = q.where(getattr(model, key) == value)
    return int((await db.execute(q)).scalar_one())


# --------------------------------------------------------------------------- idempotency


async def test_same_file_twice_is_idempotent(db, user_id):
    data = camt(
        [
            entry("2026-03-05", "-12.30", "Example Bakery", ref="R1"),
            entry("2026-03-06", "100.00", "Pay", ref="R2"),
        ],
        start="2026-03-01",
        end="2026-03-31",
        opening="500.00",
    )
    first = await run_import(db, user_id, data)
    assert first.duplicate_file is False
    assert first.total("rows_inserted") == 2

    second = await run_import(db, user_id, data)
    assert second.duplicate_file is True
    assert second.legacy_response()["duplicate_file"] is True
    assert second.total("rows_inserted") == 2  # the stored report of the first run
    assert await count(db, Transaction, user_id=user_id) == 2
    assert await count(db, ImportBatch, user_id=user_id) == 1


async def test_overlapping_statement_no_duplicates(db, user_id):
    march = camt(
        [entry("2026-03-05", "-10.00", "A", ref="R1"), entry("2026-03-20", "-20.00", "B", ref="R2")],
        start="2026-03-01",
        end="2026-03-31",
        opening="100.00",
    )
    # Starts mid-month, repeats B and adds C. Opening is the balance on March 10.
    overlap = camt(
        [entry("2026-03-20", "-20.00", "B", ref="R2"), entry("2026-04-02", "-5.00", "C", ref="R3")],
        start="2026-03-10",
        end="2026-04-30",
        opening="90.00",
    )
    await run_import(db, user_id, march, "march.xml")
    report = await run_import(db, user_id, overlap, "overlap.xml")
    assert report.total("rows_duplicate") == 1
    assert report.total("rows_inserted") == 1
    account = (await db.execute(select(Account).where(Account.user_id == user_id))).scalar_one()
    assert len(await rows_of(db, account.id)) == 3


async def test_repeated_reference_inside_one_statement_keeps_every_line(db, user_id):
    data = camt(
        [entry("2026-03-05", "-7.00", "Same", ref="DUP"), entry("2026-03-05", "-7.00", "Same", ref="DUP")],
        start="2026-03-01",
        end="2026-03-31",
        opening=None,
    )
    report = await run_import(db, user_id, data)
    assert report.total("rows_inserted") == 2
    again = await run_import(db, user_id, data + b"\n")  # other bytes, same lines
    assert again.total("rows_duplicate") == 2
    assert again.total("rows_inserted") == 0


async def test_identical_payments_both_kept(db, user_id):
    csv = valiant_csv(
        [
            ("07.03.26", "Kartenzahlung Example Kiosk", "-4.50"),
            ("07.03.26", "Kartenzahlung Example Kiosk", "-4.50"),
        ]
    )
    report = await run_import(db, user_id, csv, "export.csv")
    assert report.total("rows_inserted") == 2
    account = (await db.execute(select(Account).where(Account.user_id == user_id))).scalar_one()
    keys = {r.dedup_key for r in await rows_of(db, account.id)}
    assert len(keys) == 2


# --------------------------------------------------------------------------- identity of reference-less lines

KIOSK = "Kartenzahlung Example Kiosk"


async def _csv_import(db, user_id, rows, name):
    return await run_import(db, user_id, valiant_csv(rows), name, connector_code="valiant_csv")


async def _account_rows(db, user_id):
    account = (await db.execute(select(Account).where(Account.user_id == user_id))).scalar_one()
    return await rows_of(db, account.id)


async def test_same_statement_exported_twice_adds_nothing(db, user_id):
    rows = [("03.03.26", "Miete", "-1000.00"), ("07.03.26", KIOSK, "-4.50"), ("07.03.26", KIOSK, "-4.50")]
    await _csv_import(db, user_id, rows, "a.csv")
    again = await run_import(
        db, user_id, valiant_csv(rows) + b"\n", "a-again.csv", connector_code="valiant_csv"
    )
    assert again.duplicate_file is False
    assert again.total("rows_duplicate") == 3
    assert again.total("rows_inserted") == 0
    assert len(await _account_rows(db, user_id)) == 3


async def test_overlapping_statements_with_two_identical_payments(db, user_id):
    """A (days 1-10) then B (days 5-15), both containing the same two identical day-7 payments."""
    a = [("02.03.26", "Miete", "-1000.00"), ("07.03.26", KIOSK, "-4.50"), ("07.03.26", KIOSK, "-4.50")]
    b = [("07.03.26", KIOSK, "-4.50"), ("07.03.26", KIOSK, "-4.50"), ("12.03.26", "Strom", "-60.00")]
    await _csv_import(db, user_id, a, "a.csv")
    report = await _csv_import(db, user_id, b, "b.csv")
    assert report.total("rows_duplicate") == 2
    assert report.total("rows_inserted") == 1
    rows = await _account_rows(db, user_id)
    assert len(rows) == 4
    assert sum(1 for r in rows if r.merchant != "Miete" and r.amount == Decimal("-4.50")) == 2


async def test_statement_with_one_of_two_identical_payments_then_statement_with_both(db, user_id):
    a = [("07.03.26", KIOSK, "-4.50")]
    b = [("07.03.26", KIOSK, "-4.50"), ("07.03.26", KIOSK, "-4.50")]
    await _csv_import(db, user_id, a, "a.csv")
    report = await _csv_import(db, user_id, b, "b.csv")
    assert report.total("rows_duplicate") == 1
    assert report.total("rows_inserted") == 1
    assert len(await _account_rows(db, user_id)) == 2


async def test_genuinely_new_identical_payment_gets_the_next_occurrence(db, user_id):
    a = [("07.03.26", KIOSK, "-4.50"), ("07.03.26", KIOSK, "-4.50")]
    b = [("07.03.26", KIOSK, "-4.50")] * 3
    await _csv_import(db, user_id, a, "a.csv")
    await _csv_import(db, user_id, b, "b.csv")
    rows = await _account_rows(db, user_id)
    assert len(rows) == 3
    assert len({r.dedup_key for r in rows}) == 3


async def test_boundary_payment_after_a_balance_proven_handoff_is_new(db, user_id):
    """Statement A ends with a coffee; the continuation B (its opening is A's closing) starts with an
    identical coffee booked later the same day. The balances prove B cannot repeat A's rows."""
    coffee = ("2026-03-10", "-5.00", "Example Cafe")
    a = camt([entry(*coffee)], start="2026-03-01", end="2026-03-10", opening="1000.00")
    b = camt([entry(*coffee)], start="2026-03-10", end="2026-03-20", opening="995.00", stmt_id="S2")
    await run_import(db, user_id, a, "a.xml")
    report = await run_import(db, user_id, b, "b.xml")
    assert report.total("rows_inserted") == 1
    assert report.total("rows_duplicate") == 0
    assert report.statements[0].reconciliation == "balanced"
    assert len(await _account_rows(db, user_id)) == 2


async def test_boundary_payment_without_balance_proof_is_read_as_a_repeat(db, user_id):
    """The documented limit: without balances an identical line in an overlapping statement is
    taken for the same payment."""
    row = [("10.03.26", KIOSK, "-4.50")]
    await _csv_import(db, user_id, row, "a.csv")
    report = await _csv_import(db, user_id, row + [("11.03.26", "Other", "-1.00")], "b.csv")
    assert report.total("rows_duplicate") == 1
    assert len(await _account_rows(db, user_id)) == 2


# --------------------------------------------------------------------------- merging with pending rows


async def test_pending_merged_in_place_keeps_id_notes_user_category(db, user_id):
    account = await make_account(db, user_id)
    category = Category(user_id=user_id, name="Bakery", type="expense")
    db.add(category)
    await db.flush()
    pending = await add_pending(
        db,
        user_id,
        account.id,
        date(2026, 3, 8),
        "-12.30",
        merchant="My bakery",
        notes="birthday cake",
        category_id=category.id,
        category_source="user",
        pending_expires_at=None,
    )
    note = Notification(
        user_id=user_id,
        account_id=account.id,
        source="valiant_mail",
        external_id="m-1",
        event_at=pending.created_at,
        received_at=pending.created_at,
        amount=Decimal("-12.30"),
        status="pending_created",
        transaction_id=pending.id,
        parser_version=1,
    )
    db.add(note)
    await db.flush()
    pending_id = pending.id

    data = camt(
        [entry("2026-03-10", "-12.30", "Example Bakery Zurich", ref="R1", value="2026-03-11")],
        start="2026-03-01",
        end="2026-03-31",
        opening="500.00",
    )
    report = await run_import(db, user_id, data)
    assert report.total("rows_merged") == 1
    assert report.total("rows_inserted") == 0

    rows = await rows_of(db, account.id)
    assert [r.id for r in rows] == [pending_id]
    row = rows[0]
    assert row.status == "booked"
    assert row.booking_date == date(2026, 3, 10)
    assert row.value_date == date(2026, 3, 11)
    assert row.date == date(2026, 3, 8)  # the event date stays
    assert row.external_ref == "R1"
    assert row.source == "valiant_camt053"
    assert row.import_batch_id == report.statements[0].batch_id
    assert row.pending_expires_at is None
    assert row.notes == "birthday cake"
    assert row.category_id == category.id and row.category_source == "user"
    assert row.merchant == "My bakery"
    assert row.match_confidence is not None and row.match_confidence > Decimal("0.5")
    assert row.description == "Example Bakery Zurich"
    await db.refresh(note)
    assert note.status == "matched"
    merge = report.statements[0].merges[0]
    assert merge.transaction_id == pending_id and "exact_amount" in merge.reasons


async def test_pending_outside_the_window_is_not_merged(db, user_id):
    account = await make_account(db, user_id)
    await add_pending(db, user_id, account.id, date(2026, 2, 1), "-12.30")
    data = camt(
        [entry("2026-03-10", "-12.30", "Bakery", ref="R1")],
        start="2026-03-01",
        end="2026-03-31",
        opening=None,
    )
    report = await run_import(db, user_id, data)
    assert report.total("rows_merged") == 0
    assert report.total("rows_inserted") == 1


async def test_two_pendings_one_line_merges_one_and_leaves_the_other(db, user_id):
    account = await make_account(db, user_id)
    first = await add_pending(db, user_id, account.id, date(2026, 3, 9), "-20.00")
    second = await add_pending(db, user_id, account.id, date(2026, 3, 9), "-20.00")
    data = camt(
        [entry("2026-03-10", "-20.00", "Shop", ref="R1")], start="2026-03-01", end="2026-03-31", opening=None
    )
    report = await run_import(db, user_id, data)
    assert report.total("rows_merged") == 1
    await db.refresh(first)
    await db.refresh(second)
    assert sorted([first.status, second.status]) == ["booked", "pending"]
    assert not any(r.needs_review for r in (first, second))  # interchangeable pending rows


async def test_ambiguous_match_with_user_edits_is_flagged_for_review(db, user_id):
    account = await make_account(db, user_id)
    plain = await add_pending(db, user_id, account.id, date(2026, 3, 9), "-20.00", merchant_raw="Alpha")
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
    data = camt(
        [entry("2026-03-10", "-20.00", "Shop", ref="R1")], start="2026-03-01", end="2026-03-31", opening=None
    )
    report = await run_import(db, user_id, data)
    merged = [r for r in (plain, edited) if r.status == "booked" or False]
    await db.refresh(plain)
    await db.refresh(edited)
    merged = [r for r in (plain, edited) if r.status == "booked"]
    assert len(merged) == 1
    assert merged[0].needs_review is True and merged[0].review_reason == "ambiguous_match"
    assert report.statements[0].needs_review is True


async def test_expired_pending_is_revived_by_a_late_statement(db, user_id):
    account = await make_account(db, user_id)
    expired = await add_pending(db, user_id, account.id, date(2026, 3, 9), "-20.00")
    expired.status = "void"
    expired.void_reason = "expired"
    await db.flush()
    data = camt(
        [entry("2026-03-10", "-20.00", "Shop", ref="R1")], start="2026-03-01", end="2026-03-31", opening=None
    )
    report = await run_import(db, user_id, data)
    assert report.total("rows_merged") == 1
    await db.refresh(expired)
    assert expired.status == "booked" and expired.void_reason is None
    assert len(await rows_of(db, account.id)) == 1


# --------------------------------------------------------------------------- statement authority


async def test_balanced_statement_voids_unmatched_pending(db, user_id):
    # February gives the account an independent anchor; March continues it and is balanced.
    feb = camt(
        [entry("2026-02-10", "-5.00", "Earlier", ref="F1")],
        start="2026-02-01",
        end="2026-02-28",
        opening="105.00",
    )
    await run_import(db, user_id, feb, "feb.xml")
    account = (await db.execute(select(Account).where(Account.user_id == user_id))).scalar_one()
    stale = await add_pending(db, user_id, account.id, date(2026, 3, 5), "-99.00", pending_expires_at=None)
    recent = await add_pending(
        db, user_id, account.id, date(2026, 3, 30), "-8.00"
    )  # after period_end - window
    edited = await add_pending(
        db,
        user_id,
        account.id,
        date(2026, 3, 6),
        "-1.00",
        notes="keep me",
        notes_source="user",
        merchant="Mine",
    )
    outside = await add_pending(db, user_id, account.id, date(2026, 4, 15), "-3.00")
    data = camt(
        [entry("2026-03-10", "-12.30", "Bakery", ref="R1")],
        start="2026-03-01",
        end="2026-03-31",
        opening="100.00",
    )
    report = await run_import(db, user_id, data)
    assert report.statements[0].reconciliation == "balanced"
    assert report.total("voided") == 2
    for row in (stale, recent, edited, outside):
        await db.refresh(row)
    assert (stale.status, stale.void_reason, stale.needs_review) == ("void", "not_in_statement", False)
    assert recent.status == "pending"
    assert outside.status == "pending"
    # An edited row is voided too (kept pending it would count twice) but flagged, with notes intact.
    assert (edited.status, edited.void_reason) == ("void", "not_in_statement")
    assert edited.needs_review and edited.notes == "keep me"


async def test_a_lone_statement_is_unverified_and_never_voids_pending(db, user_id):
    """The ledger check of a first statement only repeats its own sums: no independent anchor."""
    account = await make_account(db, user_id)
    stale = await add_pending(db, user_id, account.id, date(2026, 3, 5), "-99.00")
    data = camt(
        [entry("2026-03-10", "-12.30", "Bakery", ref="R1")],
        start="2026-03-01",
        end="2026-03-31",
        opening="100.00",
    )
    report = await run_import(db, user_id, data)
    assert report.statements[0].reconciliation == "unverified"
    assert report.total("voided") == 0
    await db.refresh(stale)
    assert stale.status == "pending"


async def test_mismatch_statement_keeps_pending_and_flags_review(db, user_id):
    # The account's anchor disagrees with the statement: the ledger check fails after the import.
    account = await make_account(
        db, user_id, opening_balance=Decimal("105.00"), opening_balance_date=date(2026, 2, 1)
    )
    stale = await add_pending(db, user_id, account.id, date(2026, 3, 5), "-99.00")
    data = camt(
        [entry("2026-03-10", "-12.30", "Bakery", ref="R1")],
        start="2026-03-01",
        end="2026-03-31",
        opening="100.00",
    )
    report = await run_import(db, user_id, data)
    statement = report.statements[0]
    assert statement.status == "committed"
    assert statement.reconciliation == "mismatch"
    assert statement.reconciliation_diff == Decimal("-5.00")
    assert statement.needs_review is True
    assert statement.rows_inserted == 1  # the lines are imported
    assert statement.voided == 0
    await db.refresh(stale)
    assert stale.status == "pending"  # not contradicted by an unproven statement
    from app.services import review

    queue = await review.get_queue(db, user_id)
    assert any(i.kind == "batch" and i.reason == "balance_mismatch" for i in queue.items)


async def test_statement_without_balances_never_voids_pending(db, user_id):
    account = await make_account(db, user_id)
    stale = await add_pending(db, user_id, account.id, date(2026, 3, 5), "-99.00")
    report = await run_import(
        db, user_id, valiant_csv([("10.03.26", "Kiosk", "-1.00")]), "x.csv", account_id=account.id
    )
    assert report.statements[0].reconciliation == "not_applicable"
    await db.refresh(stale)
    assert stale.status == "pending"


# --------------------------------------------------------------------------- routing and ownership


async def test_routes_by_iban_and_autocreates_account(db, user_id):
    data = camt(
        [entry("2026-03-10", "-12.30", "Bakery", ref="R1")],
        start="2026-03-01",
        end="2026-03-31",
        opening=None,
    )
    first = await run_import(db, user_id, data)
    account = (await db.execute(select(Account).where(Account.user_id == user_id))).scalar_one()
    assert account.iban == IBAN and account.kind == "bank" and account.currency == "CHF"
    assert first.statements[0].account_id == account.id

    again = camt(
        [entry("2026-03-12", "-1.00", "Kiosk", ref="R2")], start="2026-03-01", end="2026-03-31", opening=None
    )
    await run_import(db, user_id, again, "second.xml")
    assert await count(db, Account, user_id=user_id) == 1  # routed to the existing account by its IBAN
    assert len(await rows_of(db, account.id)) == 2


async def test_another_users_iban_creates_a_new_account_for_the_caller_only(db, user_id):
    await ensure_user(db, OTHER_USER)
    foreign = await make_account(db, OTHER_USER, name="Theirs", iban=IBAN)
    data = camt(
        [entry("2026-03-10", "-12.30", "Bakery", ref="R1")],
        start="2026-03-01",
        end="2026-03-31",
        opening=None,
    )
    report = await run_import(db, user_id, data)
    mine = (await db.execute(select(Account).where(Account.user_id == user_id))).scalar_one()
    assert mine.id != foreign.id
    assert report.statements[0].account_id == mine.id
    assert await count(db, Transaction, account_id=foreign.id) == 0


async def test_explicit_foreign_account_404(db, user_id):
    await ensure_user(db, OTHER_USER)
    foreign = await make_account(db, OTHER_USER, name="Theirs", iban=OTHER_IBAN)
    data = camt(
        [entry("2026-03-10", "-12.30", "Bakery", ref="R1")],
        start="2026-03-01",
        end="2026-03-31",
        opening=None,
    )
    with pytest.raises(NotOwnedError):
        await run_import(db, user_id, data, account_id=foreign.id)
    with pytest.raises(NotOwnedError):
        await run_import(db, user_id, data, account_id="not-a-uuid")
    assert await count(db, Transaction, account_id=foreign.id) == 0
    assert await count(db, ImportBatch, user_id=user_id) == 0
    assert await count(db, Account, user_id=user_id) == 0


async def test_several_accounts_without_an_identifier_ask_for_the_account(db, user_id):
    await make_account(db, user_id, name="One", iban=None)
    await make_account(db, user_id, name="Two", iban=None)
    report = await run_import(db, user_id, valiant_csv([("10.03.26", "Kiosk", "-1.00")]), "x.csv")
    assert report.statements[0].status == "failed"
    assert "Choose the account" in (report.statements[0].error or "")
    assert await count(db, Transaction, user_id=user_id) == 0


async def test_currency_mismatch_fails_the_statement(db, user_id):
    account = await make_account(db, user_id)
    data = camt(
        [entry("2026-03-10", "-12.30", "Bakery", ref="R1")],
        start="2026-03-01",
        end="2026-03-31",
        opening=None,
        currency="EUR",
    )
    report = await run_import(db, user_id, data, account_id=account.id)
    assert report.statements[0].status == "failed"
    assert "EUR" in (report.statements[0].error or "")
    assert await count(db, Transaction, account_id=account.id) == 0


# --------------------------------------------------------------------------- atomic statements


async def test_one_bad_statement_does_not_discard_others(db, user_id):
    good = stmt(
        [entry("2026-03-10", "-12.30", "Bakery", ref="R1")],
        start="2026-03-01",
        end="2026-03-31",
        opening="100.00",
    )
    bad = stmt(
        [entry("2026-04-10", "-1.00", "Kiosk", ref="R2")],
        start="2026-04-01",
        end="2026-04-30",
        opening="50.00",
        closing="49.00",
        stmt_id="S2",
    )
    broken = stmt(
        [entry("2026-05-10", "-1.00", "Kiosk", ref="R3")],
        start="2026-05-01",
        end="2026-05-31",
        opening="10.00",
        closing="999.00",
        stmt_id="S3",
    )
    later = stmt(
        [entry("2026-06-10", "-2.00", "Shop", ref="R4")],
        start="2026-06-01",
        end="2026-06-30",
        opening=None,
        stmt_id="S4",
    )
    report = await run_import(db, user_id, camt_file(good, bad, broken, later))
    assert [s.status for s in report.statements] == ["committed", "committed", "failed", "committed"]
    assert report.statements[2].reconciliation == "mismatch"
    account = (await db.execute(select(Account).where(Account.user_id == user_id))).scalar_one()
    assert {r.external_ref for r in await rows_of(db, account.id)} == {"R1", "R2", "R4"}
    failed = (await db.execute(select(ImportBatch).where(ImportBatch.status == "failed"))).scalar_one()
    assert failed.part_index == 2 and failed.error
    assert failed.rows_inserted == 0


async def test_failed_part_is_retried_when_the_same_file_comes_again(db, user_id):
    account = await make_account(db, user_id)
    other = await make_account(db, user_id, name="Euro", iban=OTHER_IBAN)
    other.currency = "EUR"
    await db.flush()
    good = stmt(
        [entry("2026-03-10", "-12.30", "Bakery", ref="R1")],
        start="2026-03-01",
        end="2026-03-31",
        opening=None,
    )
    eur = stmt(
        [entry("2026-03-11", "-1.00", "Kiosk", ref="R9")],
        start="2026-03-01",
        end="2026-03-31",
        opening=None,
        iban=OTHER_IBAN,
        stmt_id="S2",
    )
    data = camt_file(good, eur)
    first = await run_import(db, user_id, data)
    assert [s.status for s in first.statements] == ["committed", "failed"]  # lines are CHF, account is EUR
    other.currency = "CHF"
    await db.flush()
    second = await run_import(db, user_id, data)
    assert second.duplicate_file is False
    assert [s.status for s in second.statements] == ["committed", "committed"]
    assert second.statements[0].rows_inserted == 1  # the stored report of the part imported earlier
    assert await count(db, Transaction, account_id=account.id) == 1
    assert await count(db, Transaction, account_id=other.id) == 1


async def test_unreadable_file_records_a_failed_batch_and_raises(db, user_id):
    with pytest.raises(Invalid):
        await run_import(
            db, user_id, b"<?xml version='1.0'?><Document><BkToCstmrStmt/></Document>", "bad.xml"
        )
    batch = (await db.execute(select(ImportBatch).where(ImportBatch.user_id == user_id))).scalar_one()
    assert batch.status == "failed" and batch.error


async def test_unsupported_format_is_rejected(db, user_id):
    with pytest.raises(Invalid):
        await run_import(db, user_id, b"just some text, not a bank file", "x.csv")


async def test_empty_mapped_file_can_be_retried_with_another_mapping(db, user_id):
    from app.connectors.base import ColumnMapping

    account = await make_account(db, user_id)
    data = b"Date;Description;Amount\n2026-03-10;Shop;-5.00\n"
    wrong = ColumnMapping(
        date_col="Date", amount_col="Amount", description_col="Description", date_format="%d.%m.%Y"
    )
    report = await run_import(
        db, user_id, data, "m.csv", account_id=account.id, connector_code="generic_csv", mapping=wrong
    )
    assert report.total("rows_inserted") == 0  # every row was unreadable with that date format
    assert report.statements[0].status == "failed"
    right = ColumnMapping(
        date_col="Date", amount_col="Amount", description_col="Description", date_format="%Y-%m-%d"
    )
    report = await run_import(
        db, user_id, data, "m.csv", account_id=account.id, connector_code="generic_csv", mapping=right
    )
    assert report.duplicate_file is False and report.total("rows_inserted") == 1


# --------------------------------------------------------------------------- classifier and AI


async def test_classifier_training_enqueued_not_inline(db, user_id, monkeypatch):
    from app.models.settings import UserSetting
    from app.services import classifier

    async def boom(*args, **kwargs):
        raise AssertionError("classifier training must not run inside the request")

    monkeypatch.setattr(classifier, "train_classifier", boom)

    async def marker():
        return (
            await db.execute(
                select(UserSetting).where(
                    UserSetting.user_id == user_id, UserSetting.key == "classifier_train_requested"
                )
            )
        ).scalar_one_or_none()

    def one(ref, day="2026-03-11", amount="-1.00"):
        return camt(
            [entry(day, amount, "Kiosk", ref=ref)], start="2026-03-01", end="2026-03-31", opening=None
        )

    await run_import(
        db,
        user_id,
        camt(
            [entry("2026-03-10", "-12.30", "Bakery", ref="R1")],
            start="2026-03-01",
            end="2026-03-31",
            opening=None,
        ),
    )
    first = await marker()
    assert first is not None and first.is_secret is False  # the marker the classifier_train_queued job reads
    await run_import(db, user_id, one("R2"), "b.xml")
    assert await count(db, UserSetting, user_id=user_id, key="classifier_train_requested") == 1  # one marker

    # an import that changes nothing asks for nothing
    await db.delete(await marker())
    await db.flush()
    await run_import(db, user_id, one("R2") + b"\n", "c.xml")
    assert await marker() is None


async def test_agent_import_writes_an_audit_row_without_amounts(db, user_id):
    from app.models.audit import AuditLog

    data = camt(
        [entry("2026-03-10", "-12.30", "Bakery", ref="R1")],
        start="2026-03-01",
        end="2026-03-31",
        opening=None,
    )
    await ingest_statement_file(db, actor(user_id, ActorKind.AGENT), data=data, filename="a.xml")
    row = (
        await db.execute(
            select(AuditLog).where(AuditLog.user_id == user_id, AuditLog.action == "import.statement_file")
        )
    ).scalar_one()
    assert row.after["inserted"] == 1
    assert "12.30" not in str(row.after)


# --------------------------------------------------------------------------- categorization


async def test_rule_chain_categorizes_and_counts(db, user_id):
    from app.services.defaults import seed_defaults

    await seed_defaults(db, user_id)
    data = camt(
        [
            entry("2026-03-05", "-1800.00", "Miete Wohnung Maerz", ref="R1"),
            entry("2026-03-06", "-15.30", "Migros Zuerich", ref="R2"),
            entry("2026-03-07", "-3.00", "Zzzqx Unknownplace", ref="R3"),
        ],
        start="2026-03-01",
        end="2026-03-31",
        opening=None,
    )
    report = await run_import(db, user_id, data)
    statement = report.statements[0]
    assert statement.categorized == 2 and statement.uncategorized == 1
    rows = {r.external_ref: r for r in await _account_rows(db, user_id)}
    rent = (
        await db.execute(select(Category).where(Category.user_id == user_id, Category.name == "Rent"))
    ).scalar_one()
    assert rows["R1"].category_id == rent.id and rows["R1"].category_source == "rule"
    assert rows["R3"].category_id is None
    assert rows["R2"].category_source in {"merchant", "history", "rule"}


async def test_ai_step_is_off_by_default(db, user_id, monkeypatch):
    from app.services import ai_categorize

    async def boom(*a, **k):
        raise AssertionError("AI must not be called when use_ai is off")

    monkeypatch.setattr(ai_categorize, "batch_categorize_with_ai", boom)
    data = camt(
        [entry("2026-03-07", "-3.00", "Zzzqx Unknownplace", ref="R3")],
        start="2026-03-01",
        end="2026-03-31",
        opening=None,
    )
    report = await run_import(db, user_id, data)
    assert report.statements[0].uncategorized == 1


async def test_ai_answers_only_ever_touch_the_callers_own_rows_and_categories(db, user_id, monkeypatch):
    from app.services import ai_categorize

    await ensure_user(db, OTHER_USER)
    foreign_account = await make_account(db, OTHER_USER, name="Theirs", iban=OTHER_IBAN)
    foreign_row = Transaction(
        user_id=OTHER_USER,
        account_id=foreign_account.id,
        date=date(2026, 3, 1),
        merchant="Theirs",
        amount=Decimal("-9"),
        currency="CHF",
    )
    foreign_cat = Category(user_id=OTHER_USER, name="Foreign", type="expense")
    own_cat = Category(user_id=user_id, name="Mine", type="expense")
    db.add_all([foreign_row, foreign_cat, own_cat])
    await db.flush()

    async def fake_config(db_, uid):
        return ai_categorize.AiConfig(True, "custom", "", "m", "https://ai.example.test", "", "")

    async def fake_batch(db_, uid, txns, custom_rules=None):
        first = txns[0]
        return (
            [
                {
                    "id": first["id"],
                    "category_id": foreign_cat.id,
                    "category_name": "Foreign",
                    "confidence": 0.99,
                },
                {
                    "id": foreign_row.id,
                    "category_id": own_cat.id,
                    "category_name": "Mine",
                    "confidence": 0.99,
                },
            ],
            [],
        )

    monkeypatch.setattr(ai_categorize, "load_ai_config", fake_config)
    monkeypatch.setattr(ai_categorize, "batch_categorize_with_ai", fake_batch)
    data = camt(
        [entry("2026-03-07", "-3.00", "Zzzqx Unknownplace", ref="R3")],
        start="2026-03-01",
        end="2026-03-31",
        opening=None,
    )
    report = await run_import(db, user_id, data, use_ai=True)
    assert report.statements[0].uncategorized == 1  # the foreign category was refused
    await db.refresh(foreign_row)
    assert foreign_row.category_id is None  # another user's row untouched


async def test_ai_step_categorizes_when_configured(db, user_id, monkeypatch):
    from app.services import ai_categorize

    own_cat = Category(user_id=user_id, name="Mine", type="expense")
    db.add(own_cat)
    await db.flush()

    async def fake_config(db_, uid):
        return ai_categorize.AiConfig(True, "custom", "", "m", "https://ai.example.test", "", "")

    async def fake_batch(db_, uid, txns, custom_rules=None):
        return (
            [
                {"id": t["id"], "category_id": own_cat.id, "category_name": "Mine", "confidence": 0.9}
                for t in txns
            ],
            [],
        )

    monkeypatch.setattr(ai_categorize, "load_ai_config", fake_config)
    monkeypatch.setattr(ai_categorize, "batch_categorize_with_ai", fake_batch)
    data = camt(
        [
            entry("2026-03-07", "-3.00", "Zzzqx Unknownplace", ref="R3"),
            entry("2026-03-08", "-4.00", "Zzzqx Unknownplace", ref="R4"),
        ],
        start="2026-03-01",
        end="2026-03-31",
        opening=None,
    )
    report = await run_import(db, user_id, data, use_ai=True)
    assert report.statements[0].categorized == 2
    rows = await _account_rows(db, user_id)
    assert {r.category_source for r in rows} == {"ai"}


async def test_placeholder_merchant_of_a_pending_row_is_replaced_by_the_statement(db, user_id):
    account = await make_account(db, user_id)
    pending = await add_pending(db, user_id, account.id, date(2026, 3, 9), "-12.30", merchant="Pending")
    data = camt(
        [entry("2026-03-10", "-12.30", "Example Bakery Zurich", ref="R1")],
        start="2026-03-01",
        end="2026-03-31",
        opening=None,
    )
    await run_import(db, user_id, data)
    await db.refresh(pending)
    assert pending.status == "booked" and pending.merchant != "Pending"


async def test_database_constraint_failure_rolls_back_only_that_statement(db, user_id, monkeypatch):
    from sqlalchemy.exc import IntegrityError

    from app.ingest import apply as apply_module

    real_apply = apply_module.apply
    calls = {"n": 0}

    async def flaky_apply(db_, **kwargs):
        calls["n"] += 1
        result = await real_apply(db_, **kwargs)
        if calls["n"] == 1:
            raise IntegrityError("insert", {}, Exception("duplicate key"))
        return result

    monkeypatch.setattr(apply_module, "apply", flaky_apply)
    first = stmt(
        [entry("2026-03-10", "-1.00", "A", ref="R1")], start="2026-03-01", end="2026-03-31", opening=None
    )
    second = stmt(
        [entry("2026-04-10", "-2.00", "B", ref="R2")],
        start="2026-04-01",
        end="2026-04-30",
        opening=None,
        stmt_id="S2",
    )
    report = await run_import(db, user_id, camt_file(first, second))
    assert [s.status for s in report.statements] == ["failed", "committed"]
    assert "conflicts with data" in (report.statements[0].error or "")
    account = (await db.execute(select(Account).where(Account.user_id == user_id))).scalar_one()
    assert {r.external_ref for r in await rows_of(db, account.id)} == {"R2"}


async def test_unknown_connector_code_is_rejected(db, user_id):
    with pytest.raises(Invalid):
        await run_import(db, user_id, b"x", "x.csv", connector_code="no_such_bank")
