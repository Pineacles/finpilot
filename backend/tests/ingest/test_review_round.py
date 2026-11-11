"""Review fixes for the statement pipeline: anchoring, explicit accounts, cross-source duplicates,
the AI step, voiding, soft delete, the merge log, raw retention."""

from __future__ import annotations

import itertools
from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.core import clock
from app.core.errors import Invalid, Unprocessable
from app.models.account import Account
from app.models.categorization import Category
from app.models.ledger import ImportBatch, Transaction
from app.services import accounts, review, stats, transaction_service
from tests.fixtures.users import ensure_user
from tests.ingest.helpers import (
    OTHER_IBAN,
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


async def _the_account(db, user_id) -> Account:
    return (await db.execute(select(Account).where(Account.user_id == user_id))).scalar_one()


async def booked(db, user_id) -> Decimal:
    return await accounts.booked_balance(db, user_id, await _the_account(db, user_id))


# --------------------------------------------------------------------------- 1. opening balance anchor

JAN_ROWS = [("05.01.26", "Miete", "-100.00"), ("20.01.26", "Strom", "-50.00")]
FEB = camt(
    [entry("2026-02-10", "-10.00", "Cafe", ref="F1")], start="2026-02-01", end="2026-02-28", opening="1000.00"
)


async def test_rows_before_the_first_statement_move_the_anchor(db, user_id):
    account = await make_account(db, user_id)
    await run_import(
        db, user_id, valiant_csv(JAN_ROWS), "jan.csv", account_id=account.id, connector_code="valiant_csv"
    )
    report = await run_import(db, user_id, FEB, "feb.xml")
    assert report.statements[0].reconciliation != "mismatch"
    await db.refresh(account)
    assert account.opening_balance == Decimal("1150.00")  # 1000 minus the January rows
    assert account.opening_balance_date == date(2026, 2, 1)
    assert await booked(db, user_id) == Decimal("990.00")


async def test_rows_inserted_later_before_the_anchor_keep_the_balance(db, user_id):
    account = await make_account(db, user_id)
    await run_import(db, user_id, FEB, "feb.xml")
    assert await booked(db, user_id) == Decimal("990.00")
    await run_import(
        db, user_id, valiant_csv(JAN_ROWS), "jan.csv", account_id=account.id, connector_code="valiant_csv"
    )
    await db.refresh(account)
    assert await booked(db, user_id) == Decimal("990.00")  # the statement's closing balance still holds
    assert account.opening_balance == Decimal("1150.00")


def _month(n: int):
    start = date(2026, n, 1)
    end = (date(2026, n + 1, 1) - timedelta(days=1)) if n < 12 else date(2026, 12, 31)
    return start.isoformat(), end.isoformat()


@pytest.mark.parametrize("order", list(itertools.permutations([1, 2, 3])))
async def test_three_statements_in_any_order_give_the_same_balances(db, user, order):
    owner = await user()
    openings = {1: "1000.00", 2: "900.00", 3: "860.00"}  # -100, -40, -10
    entries = {1: "-100.00", 2: "-40.00", 3: "-10.00"}
    files = {}
    for n in (1, 2, 3):
        start, end = _month(n)
        files[n] = camt(
            [entry(f"2026-0{n}-10", entries[n], f"Payment {n}", ref=f"M{n}")],
            start=start,
            end=end,
            opening=openings[n],
            stmt_id=f"S{n}",
        )
    for n in order:
        await run_import(db, owner.id, files[n], f"m{n}.xml")
    account = await _the_account(db, owner.id)
    assert await accounts.booked_balance(db, owner.id, account) == Decimal("850.00")
    batches = (
        (
            await db.execute(
                select(ImportBatch).where(ImportBatch.user_id == owner.id).order_by(ImportBatch.period_end)
            )
        )
        .scalars()
        .all()
    )
    assert [b.reconciliation for b in batches] == ["balanced"] * 3
    assert account.reconciled_through == date(2026, 3, 31)
    assert account.opening_balance == Decimal("1000.00")


# --------------------------------------------------------------------------- 2. explicit accounts


async def test_explicit_account_must_match_the_statements_iban(db, user_id):
    account = await make_account(db, user_id, iban=OTHER_IBAN)
    data = camt(
        [entry("2026-03-10", "-1.00", "A", ref="R1")], start="2026-03-01", end="2026-03-31", opening=None
    )
    with pytest.raises(Unprocessable):
        await run_import(db, user_id, data, account_id=account.id)
    assert (await rows_of(db, account.id)) == []


async def test_explicit_account_only_for_single_statement_files(db, user_id):
    account = await make_account(db, user_id)
    one = stmt(
        [entry("2026-03-10", "-1.00", "A", ref="R1")], start="2026-03-01", end="2026-03-31", opening=None
    )
    two = stmt(
        [entry("2026-04-10", "-1.00", "B", ref="R2")],
        start="2026-04-01",
        end="2026-04-30",
        opening=None,
        stmt_id="S2",
    )
    with pytest.raises(Unprocessable):
        await run_import(db, user_id, camt_file(one, two), account_id=account.id)


async def test_explicit_account_mismatch_is_422_over_http(db, auth_client):
    account = await make_account(db, auth_client.user.id, iban=OTHER_IBAN)
    data = camt(
        [entry("2026-03-10", "-1.00", "A", ref="R1")], start="2026-03-01", end="2026-03-31", opening=None
    )
    resp = await auth_client.post(
        "/api/imports", files={"file": ("s.xml", data, "application/xml")}, data={"account_id": account.id}
    )
    assert resp.status_code == 422 and "different account" in resp.json()["detail"]


async def test_an_account_without_identifier_accepts_any_statement(db, user_id):
    account = await make_account(db, user_id, iban=None)
    data = camt(
        [entry("2026-03-10", "-1.00", "A", ref="R1")], start="2026-03-01", end="2026-03-31", opening=None
    )
    report = await run_import(db, user_id, data, account_id=account.id)
    assert report.statements[0].status == "committed"


# --------------------------------------------------------------------------- 3. cross-source duplicates

CAMT_BAKERY = camt(
    [entry("2026-03-10", "-12.30", "Example Bakery Zurich", ref="R1")],
    start="2026-03-01",
    end="2026-03-31",
    opening=None,
)
CSV_BAKERY = valiant_csv([("10.03.26", "Kartenzahlung Example Bakery Zurich", "-12.30")])


async def test_camt_then_csv_is_not_counted_twice(db, user_id):
    await run_import(db, user_id, CAMT_BAKERY, "a.xml")
    account = await _the_account(db, user_id)
    report = await run_import(
        db, user_id, CSV_BAKERY, "a.csv", account_id=account.id, connector_code="valiant_csv"
    )
    assert report.total("rows_duplicate") == 1 and report.total("rows_inserted") == 0
    rows = await rows_of(db, account.id)
    assert len(rows) == 1 and not rows[0].needs_review
    again = await run_import(
        db, user_id, CSV_BAKERY + b"\n", "a2.csv", account_id=account.id, connector_code="valiant_csv"
    )
    assert again.total("rows_inserted") == 0  # stable on re-import


async def test_csv_then_camt_is_not_counted_twice_and_the_reference_is_recorded(db, user_id):
    account = await make_account(db, user_id)
    await run_import(db, user_id, CSV_BAKERY, "a.csv", account_id=account.id, connector_code="valiant_csv")
    report = await run_import(db, user_id, CAMT_BAKERY, "a.xml")
    assert report.total("rows_duplicate") == 1 and report.total("rows_inserted") == 0
    rows = await rows_of(db, account.id)
    assert len(rows) == 1 and rows[0].source_refs == {"valiant_camt053": "R1"}
    again = await run_import(db, user_id, CAMT_BAKERY + b"\n", "a2.xml")
    assert (
        again.total("rows_inserted") == 0 and again.total("rows_duplicate") == 1
    )  # found by the recorded reference
    assert len(await rows_of(db, account.id)) == 1


async def test_uncertain_cross_source_repeat_inserts_and_flags_both(db, user_id):
    await run_import(db, user_id, CAMT_BAKERY, "a.xml")
    account = await _the_account(db, user_id)
    other_text = valiant_csv([("10.03.26", "Zzqx Qwerty Plumbing", "-12.30")])
    report = await run_import(
        db, user_id, other_text, "b.csv", account_id=account.id, connector_code="valiant_csv"
    )
    assert report.total("rows_inserted") == 1
    rows = await rows_of(db, account.id)
    assert len(rows) == 2 and all(r.needs_review and r.review_reason == "possible_duplicate" for r in rows)
    assert report.statements[0].needs_review


async def test_two_candidates_for_one_line_is_uncertain(db, user_id):
    two = camt(
        [
            entry("2026-03-10", "-12.30", "Example Bakery Zurich", ref="R1"),
            entry("2026-03-10", "-12.30", "Example Bakery Zurich", ref="R2"),
        ],
        start="2026-03-01",
        end="2026-03-31",
        opening=None,
    )
    await run_import(db, user_id, two, "a.xml")
    account = await _the_account(db, user_id)
    report = await run_import(
        db, user_id, CSV_BAKERY, "a.csv", account_id=account.id, connector_code="valiant_csv"
    )
    assert report.total("rows_inserted") == 1  # never silently dropped
    assert all(r.review_reason == "possible_duplicate" for r in await rows_of(db, account.id))


async def test_two_identical_payments_in_both_sources_pair_one_to_one(db, user_id):
    two = camt(
        [
            entry("2026-03-10", "-12.30", "Example Bakery Zurich", ref="R1"),
            entry("2026-03-10", "-12.30", "Example Bakery Zurich", ref="R2"),
        ],
        start="2026-03-01",
        end="2026-03-31",
        opening=None,
    )
    await run_import(db, user_id, two, "a.xml")
    account = await _the_account(db, user_id)
    csv = valiant_csv([("10.03.26", "Kartenzahlung Example Bakery Zurich", "-12.30")] * 2)
    report = await run_import(db, user_id, csv, "a.csv", account_id=account.id, connector_code="valiant_csv")
    assert report.total("rows_duplicate") == 2 and report.total("rows_inserted") == 0
    assert len(await rows_of(db, account.id)) == 2


# --------------------------------------------------------------------------- 4. AI step never fails an import


async def _configure_ai(monkeypatch, answer):
    from app.services import ai_categorize

    async def fake_config(db_, uid):
        return ai_categorize.AiConfig(True, "custom", "", "m", "https://ai.example.test", "", "")

    monkeypatch.setattr(ai_categorize, "load_ai_config", fake_config)
    monkeypatch.setattr(ai_categorize, "batch_categorize_with_ai", answer)


UNKNOWN = camt(
    [entry("2026-03-07", "-3.00", "Zzzqx Unknownplace", ref="R3")],
    start="2026-03-01",
    end="2026-03-31",
    opening=None,
)


async def test_ai_exception_leaves_the_import_intact(db, user_id, monkeypatch):
    async def boom(*a, **k):
        raise RuntimeError("provider down")

    await _configure_ai(monkeypatch, boom)
    report = await run_import(db, user_id, UNKNOWN, use_ai=True)
    assert report.statements[0].status == "committed" and report.statements[0].uncategorized == 1
    rows = await rows_of(db, (await _the_account(db, user_id)).id)
    assert len(rows) == 1 and rows[0].category_id is None


async def test_garbage_ai_answers_are_ignored(db, user_id, monkeypatch):
    async def garbage(db_, uid, txns, custom_rules=None):
        return (
            [
                "text",
                None,
                7,
                {"id": "nope", "category_id": 5, "confidence": "high"},
                {"id": txns[0]["id"], "category_id": "x", "confidence": "high"},
            ],
            [],
        )

    await _configure_ai(monkeypatch, garbage)
    report = await run_import(db, user_id, UNKNOWN, use_ai=True)
    assert report.statements[0].uncategorized == 1


async def test_ai_places_rows_and_updates_the_counts(db, user_id, monkeypatch):
    cat = Category(user_id=user_id, name="Mine", type="expense")
    db.add(cat)
    await db.flush()

    async def answer(db_, uid, txns, custom_rules=None):
        assert all(isinstance(t["amount"], str) for t in txns)  # amounts are sent as text
        return ([{"id": t["id"], "category_id": cat.id, "confidence": 0.9} for t in txns], [])

    await _configure_ai(monkeypatch, answer)
    report = await run_import(db, user_id, UNKNOWN, use_ai=True)
    assert report.statements[0].categorized == 1 and report.statements[0].uncategorized == 0
    row = (await rows_of(db, (await _the_account(db, user_id)).id))[0]
    assert row.category_id == cat.id and row.category_source == "ai"


# --------------------------------------------------------------------------- 5. pending expiry job


async def test_pending_expiry_job_is_registered_and_voids_expired_rows(db, user_id):
    from app.jobs import registry
    from app.jobs.registry import DailyAt, JobContext

    job = registry.all_jobs()["pending_expiry"]
    assert job.schedule == DailyAt(3, 15) and not job.per_user
    account = await make_account(db, user_id)
    old = await add_pending(
        db,
        user_id,
        account.id,
        date(2026, 3, 1),
        "-5.00",
        pending_expires_at=clock.utcnow() - timedelta(days=1),
    )
    fresh = await add_pending(
        db,
        user_id,
        account.id,
        date(2026, 3, 1),
        "-6.00",
        pending_expires_at=clock.utcnow() + timedelta(days=5),
    )
    result = await job.run(db, JobContext("pending_expiry", None, clock.utcnow()))
    assert result.items == 1
    await db.refresh(old)
    await db.refresh(fresh)
    assert (old.status, old.void_reason) == ("void", "expired") and fresh.status == "pending"


# --------------------------------------------------------------------------- 6. voided edited rows can be restored


async def test_edited_unmatched_pending_is_voided_flagged_and_restorable(db, user_id):
    feb = camt(
        [entry("2026-02-10", "-5.00", "Earlier", ref="F1")],
        start="2026-02-01",
        end="2026-02-28",
        opening="105.00",
    )
    await run_import(db, user_id, feb, "feb.xml")
    account = await _the_account(db, user_id)
    edited = await add_pending(
        db, user_id, account.id, date(2026, 3, 6), "-1.00", notes="mine", notes_source="user"
    )
    march = camt(
        [entry("2026-03-10", "-12.30", "Bakery", ref="R1")],
        start="2026-03-01",
        end="2026-03-31",
        opening="100.00",
    )
    await run_import(db, user_id, march, "march.xml")
    await db.refresh(edited)
    assert edited.status == "void" and edited.needs_review
    queue = await review.get_queue(db, user_id)
    item = next(i for i in queue.items if i.id == edited.id)
    assert "restore" in item.actions
    restored = await review.restore_transaction(db, user_id, edited.id)
    assert restored.status == "pending" and not restored.needs_review and restored.notes == "mine"
    assert restored.pending_expires_at is not None


async def test_restore_checks_ownership_and_state(db, user_id):
    from app.services.ownership import NotOwnedError

    other = await ensure_user(db, "00000000-0000-4000-8000-000000000002")
    theirs = await make_account(db, other.id, name="Theirs", iban=OTHER_IBAN)
    row = await add_pending(db, other.id, theirs.id, date(2026, 3, 1), "-1.00")
    row.status = "void"
    await db.flush()
    with pytest.raises(NotOwnedError):
        await review.restore_transaction(db, user_id, row.id)
    mine = await make_account(db, user_id)
    live = await add_pending(db, user_id, mine.id, date(2026, 3, 1), "-1.00")
    with pytest.raises(Invalid):
        await review.restore_transaction(db, user_id, live.id)


async def test_restore_endpoint(db, auth_client):
    account = await make_account(db, auth_client.user.id)
    row = await add_pending(db, auth_client.user.id, account.id, date(2026, 3, 1), "-1.00")
    row.status = "void"
    row.void_reason = "not_in_statement"
    await db.flush()
    resp = await auth_client.post(f"/api/review/transactions/{row.id}/restore")
    assert resp.status_code == 200 and resp.json()["status"] == "pending"
    assert (
        await auth_client.post("/api/review/transactions/00000000-0000-4000-8000-0000000000aa/restore")
    ).status_code == 404


# --------------------------------------------------------------------------- 7. merge keeps an automated category


async def test_merge_does_not_wipe_an_automated_category(db, user_id):
    account = await make_account(db, user_id)
    cat = Category(user_id=user_id, name="Auto", type="expense")
    db.add(cat)
    await db.flush()
    pending = await add_pending(
        db, user_id, account.id, date(2026, 3, 9), "-3.00", category_id=cat.id, category_source="rule"
    )
    await run_import(db, user_id, UNKNOWN.replace(b"2026-03-07", b"2026-03-10"), "x.xml")
    await db.refresh(pending)
    assert pending.status == "booked" and pending.category_id == cat.id and pending.category_source == "rule"


# --------------------------------------------------------------------------- 10. soft delete


async def test_deleted_transaction_is_hidden_and_not_resurrected_by_a_reimport(db, user_id):
    data = camt(
        [entry("2026-03-10", "-12.30", "Bakery", ref="R1"), entry("2026-03-11", "-1.00", "Kiosk", ref="R2")],
        start="2026-03-01",
        end="2026-03-31",
        opening=None,
    )
    await run_import(db, user_id, data, "a.xml")
    account = await _the_account(db, user_id)
    victim = (await rows_of(db, account.id))[0]
    await transaction_service.delete_transaction(db, user_id, victim.id)
    await db.refresh(victim)
    assert victim.status == "void" and victim.void_reason == "deleted_by_user" and victim.external_ref
    listed = await transaction_service.list_transactions(db, user_id)
    assert victim.id not in {t.id for t in listed}
    monthly = await stats.monthly_stats(db, user_id, year=2026, month=3)
    assert monthly["summary"]["txn_count"] == 1

    again = await run_import(db, user_id, data + b"\n", "a2.xml")  # an overlapping re-import
    assert again.total("rows_inserted") == 0 and again.total("rows_duplicate") == 2
    assert len(await rows_of(db, account.id)) == 2

    queue = await review.get_queue(db, user_id)
    assert any(i.kind == "deleted_transaction" and i.id == victim.id for i in queue.items)
    await review.restore_transaction(db, user_id, victim.id)
    await db.refresh(victim)
    assert victim.status == "booked"


async def test_bulk_delete_is_soft_too(db, user_id):
    account = await make_account(db, user_id)
    rows = [
        Transaction(
            user_id=user_id,
            account_id=account.id,
            date=date(2026, 3, 1),
            merchant="M",
            amount=Decimal("-1"),
            currency="CHF",
        )
        for _ in range(2)
    ]
    db.add_all(rows)
    await db.flush()
    assert await transaction_service.bulk_delete_transactions(db, user_id, [r.id for r in rows]) == 2
    assert {r.status for r in rows} == {"void"}


# --------------------------------------------------------------------------- 11. merge log and swap


async def test_merge_log_records_what_was_replaced(db, user_id):
    account = await make_account(db, user_id)
    pending = await add_pending(
        db, user_id, account.id, date(2026, 3, 9), "-12.30", merchant_raw="Bakery", description="notified"
    )
    data = camt(
        [entry("2026-03-10", "-12.30", "Example Bakery Zurich", ref="R1")],
        start="2026-03-01",
        end="2026-03-31",
        opening=None,
    )
    await run_import(db, user_id, data)
    await db.refresh(pending)
    log = pending.merge_log[-1]
    assert log["previous"]["status"] == "pending" and log["previous"]["amount"] == "-12.30"
    assert log["previous"]["merchant_raw"] == "Bakery" and log["previous"]["source"] == "valiant_mail"
    assert log["previous"]["booking_date"] is None and log["previous"]["external_ref"] is None
    assert log["applied"]["external_ref"] == "R1" and log["match"]["reasons"]


async def _ambiguous(db, user_id):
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
    await run_import(db, user_id, data)
    await db.refresh(plain)
    await db.refresh(edited)
    merged, other = (plain, edited) if plain.status == "booked" else (edited, plain)
    return account, merged, other


async def test_swap_moves_the_line_to_the_competing_pending_row(db, user_id):
    _, merged, other = await _ambiguous(db, user_id)
    assert merged.needs_review and merged.review_reason == "ambiguous_match"
    queue = await review.get_queue(db, user_id)
    assert "swap_match" in next(i for i in queue.items if i.id == merged.id).actions
    first, second = await review.swap_match(db, user_id, merged.id)
    await db.refresh(merged)
    await db.refresh(other)
    assert merged.status == "pending" and merged.external_ref is None and not merged.needs_review
    assert other.status == "booked" and other.external_ref == "R1" and other.booking_date == date(2026, 3, 10)
    assert other.merge_log[-1]["action"] == "took_line" and merged.merge_log[-1]["action"] == "reverted"
    assert {first.id, second.id} == {merged.id, other.id}


async def test_swap_exchanges_two_lines_of_one_statement(db, user_id):
    account = await make_account(db, user_id)
    a = await add_pending(db, user_id, account.id, date(2026, 3, 9), "-20.00", notes="a", notes_source="user")
    b = await add_pending(db, user_id, account.id, date(2026, 3, 9), "-20.00", notes="b", notes_source="user")
    data = camt(
        [
            entry("2026-03-10", "-20.00", "Alpha store", ref="R1"),
            entry("2026-03-10", "-20.00", "Beta store", ref="R2"),
        ],
        start="2026-03-01",
        end="2026-03-31",
        opening=None,
    )
    await run_import(db, user_id, data)
    await db.refresh(a)
    await db.refresh(b)
    assert a.status == b.status == "booked" and a.needs_review and b.needs_review
    refs_before = {a.id: a.external_ref, b.id: b.external_ref}
    await review.swap_match(db, user_id, a.id)
    await db.refresh(a)
    await db.refresh(b)
    assert a.external_ref == refs_before[b.id] and b.external_ref == refs_before[a.id]
    assert (a.notes, b.notes) == ("a", "b") and not a.needs_review and not b.needs_review
    assert a.merge_log[-1]["action"] == "swapped"


async def test_swap_checks_ownership(db, user_id):
    from app.services.ownership import NotOwnedError

    _, merged, other = await _ambiguous(db, user_id)
    stranger = await ensure_user(db, "00000000-0000-4000-8000-000000000002")
    with pytest.raises(NotOwnedError):
        await review.swap_match(db, stranger.id, merged.id)
    foreign_account = await make_account(db, stranger.id, name="Theirs", iban=OTHER_IBAN)
    foreign = await add_pending(db, stranger.id, foreign_account.id, date(2026, 3, 9), "-20.00")
    with pytest.raises(NotOwnedError):
        await review.swap_match(db, user_id, merged.id, with_id=foreign.id)
    with pytest.raises(Invalid):
        await review.swap_match(db, user_id, other.id)  # never merged from a statement


async def test_swap_endpoint(db, auth_client):
    _, merged, other = await _ambiguous(db, auth_client.user.id)
    resp = await auth_client.post(f"/api/review/transactions/{merged.id}/swap-match", json={})
    assert resp.status_code == 200
    await db.refresh(other)
    assert other.status == "booked"


# --------------------------------------------------------------------------- 13. small things


async def test_failed_statement_is_not_counted_twice_in_the_legacy_response(db, user_id):
    good = stmt(
        [entry("2026-03-10", "-1.00", "A", ref="R1")], start="2026-03-01", end="2026-03-31", opening=None
    )
    bad = stmt(
        [entry("2026-04-10", "-1.00", "B", ref="R2")],
        start="2026-04-01",
        end="2026-04-30",
        opening="10.00",
        closing="999.00",
        stmt_id="S2",
    )
    report = await run_import(db, user_id, camt_file(good, bad))
    assert report.legacy_response()["failed"] == 1


async def test_two_accounts_sharing_a_label_ask_for_the_account(db, user_id):
    await make_account(db, user_id, name="One", iban=None, external_label="Konto main")
    await make_account(db, user_id, name="Two", iban=None, external_label="Konto main")
    data = camt(
        [entry("2026-03-10", "-1.00", "A", ref="R1")],
        start="2026-03-01",
        end="2026-03-31",
        opening=None,
        iban=None,
        label="Konto main",
    )
    report = await run_import(db, user_id, data)
    assert report.statements[0].status == "failed" and "Choose the account" in (
        report.statements[0].error or ""
    )


async def test_account_schema_documents_the_balance(db, auth_client):
    from app.schemas.dashboard import AccountOut

    props = AccountOut.model_json_schema()["properties"]
    assert "booked plus pending" in props["balance"]["description"]
    assert "opening balance" in props["balance_date"]["description"]


# --------------------------------------------------------------------------- 12. raw retention


async def test_every_part_stores_the_same_encrypted_file_or_none(db, user_id, monkeypatch):
    from app.core import crypto
    from app.core.config import settings

    one = stmt(
        [entry("2026-03-10", "-1.00", "A", ref="R1")], start="2026-03-01", end="2026-03-31", opening=None
    )
    two = stmt(
        [entry("2026-04-10", "-1.00", "B", ref="R2")],
        start="2026-04-01",
        end="2026-04-30",
        opening=None,
        stmt_id="S2",
    )
    data = camt_file(one, two)
    await run_import(db, user_id, data, "kept.xml")
    stored = (
        (await db.execute(select(ImportBatch.raw_enc).where(ImportBatch.filename == "kept.xml")))
        .scalars()
        .all()
    )
    assert len(stored) == 2 and all(token is not None and data not in token for token in stored)
    assert {crypto.decrypt_bytes(token) for token in stored} == {data}

    monkeypatch.setattr(settings, "TOKEN_ENCRYPTION_KEY", "")
    await run_import(db, user_id, data + b"\n", "nokey.xml")
    assert set(
        (await db.execute(select(ImportBatch.raw_enc).where(ImportBatch.filename == "nokey.xml"))).scalars()
    ) == {None}
    monkeypatch.setattr(settings, "IMPORT_KEEP_RAW", False)
    await run_import(db, user_id, data + b"\n\n", "off.xml")
    assert set(
        (await db.execute(select(ImportBatch.raw_enc).where(ImportBatch.filename == "off.xml"))).scalars()
    ) == {None}


async def test_raw_purge_clears_old_statement_files(db, user_id):
    from app.jobs import registry
    from app.jobs.registry import JobContext

    await run_import(db, user_id, CAMT_BAKERY, "old.xml")
    await run_import(db, user_id, CAMT_BAKERY + b"\n", "new.xml")
    old = (await db.execute(select(ImportBatch).where(ImportBatch.filename == "old.xml"))).scalar_one()
    old.created_at = clock.utcnow() - timedelta(days=400)
    await db.flush()
    await registry.all_jobs()["raw_purge"].run(db, JobContext("raw_purge", None, clock.utcnow()))
    await db.refresh(old)
    new = (await db.execute(select(ImportBatch).where(ImportBatch.filename == "new.xml"))).scalar_one()
    assert old.raw_enc is None and new.raw_enc is not None
    assert old.status == "committed"  # only the raw copy goes
