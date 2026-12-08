"""Viseca card bills through the whole import: the card account is created from the bill, the bank debits
that pay it are paired as transfers, and months without a bill are filled with placeholder rows, so that
creating and pairing the card never moves net worth and nothing is counted as spending twice.

Every name, digit and amount is invented."""

from __future__ import annotations

from datetime import UTC, date
from decimal import Decimal

from sqlalchemy import func, select

from app.models.account import Account
from app.models.categorization import Category
from app.models.ledger import CardStatement, ImportBatch, Transaction
from app.services import card_statements, defaults, review, stats_trend
from app.services import stats as stats_service
from tests.connectors import viseca_text as vt
from tests.connectors.pdf_builder import build_pdf
from tests.fixtures.users import ensure_user
from tests.ingest.helpers import camt, entry, make_account, rows_of, run_import

D = Decimal
PAYEE = "CH5604835012345678009"
QRR = vt.QR_REF.replace(" ", "")
PAY_TEXT = "Viseca Payment Services"


def pdf(bill: vt.Bill) -> bytes:
    return build_pdf(vt.lines(bill))


def bill_march() -> vt.Bill:
    return vt.Bill(
        bill_date="14.03.2026",
        previous_date="14.02.26",
        previous_total=D("100.00"),
        payments=[("06.03.26", "06.03.26", D("100.00"))],
        fees=[("Rechnungsgebühr", D("2.00"))],
        purchases=[
            vt.Purchase("16.02.26", "17.02.26", "Example Grocer, Zurich CH", D("20.00")),
            vt.Purchase("01.03.26", "02.03.26", "Example Cafe, Bern CH", D("25.00")),
            vt.Purchase(
                "10.03.26",
                "11.03.26",
                "EXAMPLE*NOODLES, SEOUL KR",
                D("15.00"),
                None,
                ("KRW", "25'000.00", "0.0006", "10.03.26"),
            ),
        ],
    )  # total 62.00


def bill_april() -> vt.Bill:
    return vt.Bill(
        bill_date="14.04.2026",
        previous_date="14.03.26",
        previous_total=D("62.00"),
        payments=[("02.04.26", "02.04.26", D("62.00"))],
        fees=[("Rechnungsgebühr", D("2.00"))],
        purchases=[
            vt.Purchase("20.03.26", "21.03.26", "Example Grocer, Zurich CH", D("30.00")),
            vt.Purchase("05.04.26", "06.04.26", "Example Kiosk, Bern CH", D("10.00")),
        ],
    )  # total 42.00


def pay(day: str, amount: str, ref: str):
    return entry(day, amount, PAY_TEXT, ref=ref, iban=PAYEE, qrr=QRR)


def bank_file() -> bytes:
    return camt(
        [
            pay("2026-01-06", "-80.00", "P1"),
            pay("2026-03-06", "-100.00", "P2"),
            pay("2026-04-02", "-62.00", "P3"),
            pay("2026-05-05", "-30.00", "P4"),
            entry(
                "2026-03-20",
                "-10.00",
                "Zahlung - Example Shop - 20.03.2026 10:00 - Karten-Nr. 535445******1111",
                ref="X1",
            ),
        ],
        start="2026-01-01",
        end="2026-05-31",
        opening=None,
    )


async def make_bank(db, user_id) -> Account:
    return await make_account(
        db, user_id, name="Bank", opening_balance=D("1000.00"), opening_balance_date=date(2026, 1, 1)
    )


async def nw(db, user_id) -> dict[str, Decimal]:
    series = await stats_trend.net_worth_series(db, user_id, 330)
    return {p["date"]: p["net_worth"] for p in series["points"]}


async def card_of(db, user_id) -> Account:
    return (
        await db.execute(select(Account).where(Account.user_id == user_id, Account.kind == "card"))
    ).scalar_one()


async def live_rows(db, account_id) -> list[Transaction]:
    rows = await rows_of(db, account_id)
    return [r for r in rows if r.status != "void"]


# --------------------------------------------------------------------------- the card account


async def test_the_card_is_created_from_the_bill_and_paired_with_the_bank(db, user_id):
    bank = await make_bank(db, user_id)
    await run_import(db, user_id, bank_file(), account_id=bank.id)
    report = await run_import(db, user_id, pdf(bill_march()), "march.pdf")
    assert report.connector == "viseca_pdf" and report.statements[0].status == "committed"

    card = await card_of(db, user_id)
    assert (card.name, card.card_last4, card.institution, card.currency) == (
        "Cumulus Visa",
        "7777",
        "viseca",
        "CHF",
    )
    assert card.settlement_account_id == bank.id
    assert card.settlement_match["counterparty_ibans"] == [PAYEE]
    assert (card.opening_balance, card.opening_balance_date) == (D("0"), date(2026, 1, 1))

    statements = (
        (await db.execute(select(CardStatement).where(CardStatement.card_account_id == card.id)))
        .scalars()
        .all()
    )
    assert len(statements) == 4  # every Viseca debit of the bank, found by the creditor IBAN
    paired = [r for r in await rows_of(db, bank.id) if r.kind == "settlement"]
    assert len(paired) == 4 and all(r.transfer_peer_id for r in paired)
    plain = next(r for r in await rows_of(db, bank.id) if r.amount == D("-10.00"))
    assert plain.kind == "regular"


async def test_creating_and_pairing_the_card_does_not_move_net_worth(db, user_id):
    bank = await make_bank(db, user_id)
    await run_import(db, user_id, bank_file(), account_id=bank.id)
    before = await nw(db, user_id)
    await run_import(db, user_id, pdf(bill_march()), "march.pdf")
    after = await nw(db, user_id)
    owed = {  # what the card adds: its balance on each day, the bank payments are not counted twice
        "2026-02-13": D("0"),
        "2026-02-14": D("-100"),
        "2026-02-17": D("-120"),
        "2026-03-02": D("-145"),
        "2026-03-06": D("-45"),
        "2026-03-11": D("-60"),
        "2026-03-14": D("-62"),
        "2026-04-02": D("0"),
        "2026-05-05": D("0"),
        "2026-05-20": D("0"),
    }  # fmt: skip  (the April payment pays the 62 the March bill closed with; later ones owe nothing new)
    for day, expected in owed.items():
        assert after[day] - before[day] == expected, day
    for day, value in before.items():  # before the bill's own period only the bank's payments exist
        if day < "2026-02-14":
            assert after[day] == value, day


async def test_a_card_with_payments_and_no_bill_at_all_cannot_move_net_worth(db, user_id):
    bank = await make_bank(db, user_id)
    await run_import(db, user_id, bank_file(), account_id=bank.id)
    before = await nw(db, user_id)
    card = await make_account(
        db, user_id, name="Manual card", kind="card", iban=None, institution="viseca", opening_balance=D("0"),
        opening_balance_date=date(2026, 1, 1),
    )  # fmt: skip
    await card_statements.configure_settlement(
        db, user_id, card.id, settlement_account_id=bank.id, counterparty_ibans=[PAYEE], bills=True
    )
    assert len([r for r in await rows_of(db, bank.id) if r.kind == "settlement"]) == 4
    assert await nw(db, user_id) == before
    assert not await review._card_statement_items(db, user_id)


async def test_each_bill_reconciles_and_payments_are_transfers_not_spending(db, user_id):
    bank = await make_bank(db, user_id)
    await run_import(db, user_id, bank_file(), account_id=bank.id)
    await run_import(db, user_id, pdf(bill_march()), "march.pdf")
    await run_import(db, user_id, pdf(bill_april()), "april.pdf")
    card = await card_of(db, user_id)
    batches = (
        (
            await db.execute(
                select(ImportBatch).where(ImportBatch.account_id == card.id).order_by(ImportBatch.period_end)
            )
        )
        .scalars()
        .all()
    )
    assert [b.reconciliation for b in batches][-1] == "balanced"
    assert [(b.opening_balance, b.closing_balance) for b in batches] == [
        (D("-100.00"), D("-62.00")),
        (D("-62.00"), D("-42.00")),
    ]
    march = await stats_service.monthly_stats(db, user_id, 2026, 3)
    february = await stats_service.monthly_stats(db, user_id, 2026, 2)
    april = await stats_service.monthly_stats(db, user_id, 2026, 4)
    # purchases count on their own day, a fee on the bill date; payments and placeholders never count
    assert february["summary"]["expenses"] == D("20.00")
    assert march["summary"]["expenses"] == D(
        "82.00"
    )  # 25 + 15 + 2 (bill fee) + 30 (April bill) + the bank's own 10
    assert april["summary"]["expenses"] == D("12.00")


async def test_payments_are_checked_against_the_known_bill_totals_and_nothing_is_left_for_review(db, user_id):
    bank = await make_bank(db, user_id)
    await run_import(db, user_id, bank_file(), account_id=bank.id)
    await run_import(db, user_id, pdf(bill_march()), "march.pdf")
    await run_import(db, user_id, pdf(bill_april()), "april.pdf")
    card = await card_of(db, user_id)
    by_amount = {
        s.amount_due: s.status
        for s in (
            await db.execute(select(CardStatement).where(CardStatement.card_account_id == card.id))
        ).scalars()
    }
    assert by_amount[D("100.00")] == "matched" and by_amount[D("62.00")] == "matched"
    assert by_amount[D("80.00")] == "manual" and by_amount[D("30.00")] == "manual"  # no bill to compare with
    assert not await review._card_statement_items(db, user_id)


async def _world(db, user_id, order: str):
    await ensure_user(db, user_id)
    bank = await make_account(
        db, user_id, name="Bank", opening_balance=D("1000.00"), opening_balance_date=date(2026, 1, 1)
    )
    files = {
        "B": (bank_file(), "bank.xml", {"account_id": bank.id}),
        "M": (pdf(bill_march()), "m.pdf", {}),
        "A": (pdf(bill_april()), "a.pdf", {}),
    }
    for key in order:
        data, name, kw = files[key]
        await run_import(db, user_id, data, name, **kw)
    card = (
        await db.execute(select(Account).where(Account.user_id == user_id, Account.kind == "card"))
    ).scalar_one()
    rows = []
    for acc in (bank, card):
        rows += [
            (
                r.kind,
                r.status,
                str(r.amount),
                str(r.date),
                r.source,
                "" if r.kind == "settlement" else r.merchant,
            )
            for r in await live_rows(db, acc.id)
        ]
    rows.sort()
    batches = sorted(
        (str(b.period_end), b.reconciliation)
        for b in (await db.execute(select(ImportBatch).where(ImportBatch.account_id == card.id))).scalars()
    )
    statuses = sorted(
        (str(s.amount_due), s.status)
        for s in (
            await db.execute(select(CardStatement).where(CardStatement.card_account_id == card.id))
        ).scalars()
    )
    return rows, batches, statuses, await nw(db, user_id)


async def test_import_order_does_not_change_the_end_state(db):
    forward = await _world(db, "00000000-0000-4000-8000-0000000000a1", "BMA")
    backward = await _world(db, "00000000-0000-4000-8000-0000000000a2", "AMB")
    middle = await _world(db, "00000000-0000-4000-8000-0000000000a3", "MBA")
    for part in range(4):
        assert forward[part] == backward[part], part
        assert forward[part] == middle[part], part


# --------------------------------------------------------------------------- placeholders


async def test_placeholders_stand_for_the_unbilled_months_and_are_no_spending(db, user_id):
    bank = await make_bank(db, user_id)
    await run_import(db, user_id, bank_file(), account_id=bank.id)
    await run_import(db, user_id, pdf(bill_march()), "march.pdf")
    card = await card_of(db, user_id)
    placeholders = [
        r for r in await live_rows(db, card.id) if r.source == "derived" and r.kind == "adjustment"
    ]
    assert placeholders and all(r.merchant == "Card spending not itemised" for r in placeholders)
    # before the bill: the opening balance of the bill (owed 100.00) is reached by one booked row
    fill = next(r for r in placeholders if (r.external_ref or "").startswith("gapfill:"))
    assert (fill.amount, fill.status, fill.booking_date) == (
        D("-100.00") - D("0") + D("0"),
        "booked",
        date(2026, 2, 14),
    )
    spending = await stats_service.monthly_stats(db, user_id, 2026, 1)
    assert spending["summary"]["expenses"] == 0  # January's payment is no spending, nor are the placeholders


async def test_uploading_the_bill_of_a_period_replaces_its_placeholders(db, user_id):
    bank = await make_bank(db, user_id)
    await run_import(db, user_id, bank_file(), account_id=bank.id)
    await run_import(db, user_id, pdf(bill_march()), "march.pdf")
    card = await card_of(db, user_id)
    before = {
        r.external_ref
        for r in await live_rows(db, card.id)
        if r.source == "derived" and (r.external_ref or "").startswith("gap")
    }
    await run_import(db, user_id, pdf(bill_april()), "april.pdf")
    after = {
        r.external_ref
        for r in await live_rows(db, card.id)
        if r.source == "derived" and (r.external_ref or "").startswith("gap")
    }
    assert before != after
    # the April payment (62.00) lies in the April bill's period now: no placeholder for it any more
    apr_payment = next(r for r in await rows_of(db, bank.id) if r.amount == D("-62.00"))
    assert not any(ref == f"gap:{apr_payment.transfer_peer_id}" for ref in after)


# --------------------------------------------------------------------------- fees and idempotency


async def test_interest_and_reminder_fees_are_spending_in_bank_fees(db, user_id):
    await defaults.seed_defaults(db, user_id)
    bill = vt.bill_overdue()
    await run_import(db, user_id, pdf(bill), "overdue.pdf")
    card = await card_of(db, user_id)
    fees = [r for r in await live_rows(db, card.id) if r.merchant_raw in ("Viseca fee", "Viseca interest")]
    assert len(fees) == 3
    names = {
        c.id: c.name
        for c in (await db.execute(select(Category).where(Category.user_id == user_id))).scalars()
    }
    assert {names.get(r.category_id) for r in fees} == {"Bank Fees"}
    assert all(r.kind == "regular" for r in fees)
    jan = await stats_service.monthly_stats(db, user_id, 2026, 1)
    assert jan["summary"]["expenses"] >= D("38.20")


async def test_same_file_twice_changes_nothing_and_a_rescan_adds_no_rows(db, user_id):
    bank = await make_bank(db, user_id)
    await run_import(db, user_id, bank_file(), account_id=bank.id)
    data = pdf(bill_march())
    await run_import(db, user_id, data, "march.pdf")
    card = await card_of(db, user_id)

    async def snapshot():
        rows = await db.execute(
            select(Transaction.id, Transaction.amount, Transaction.status, Transaction.kind)
        )
        return sorted(tuple(map(str, r)) for r in rows), (
            await db.execute(select(func.count(ImportBatch.id)))
        ).scalar_one()

    state = await snapshot()
    again = await run_import(db, user_id, data, "march-again.pdf")
    assert again.duplicate_file is True
    assert await snapshot() == state
    # the same bill downloaded again with other bytes (an extra text line): lines are known, nothing is added
    rescan = bill_march()
    changed = vt.lines(rescan) + ["Zusatzinformation"]
    report = await run_import(db, user_id, build_pdf(changed), "march-rescan.pdf")
    assert report.statements[0].rows_inserted == 0
    assert (
        len([r for r in await live_rows(db, card.id) if r.source == "viseca_pdf"]) == 5
    )  # payment, fee, 3 purchases


async def test_a_bill_that_does_not_reconcile_writes_nothing(db, user_id):
    bill = bill_march()
    bill.wrong_total = D("62.01")
    before = (await db.execute(select(func.count(Transaction.id)))).scalar_one()
    import pytest

    from app.core.errors import Invalid

    with pytest.raises(Invalid):
        await run_import(db, user_id, pdf(bill), "bad.pdf")
    assert (await db.execute(select(func.count(Transaction.id)))).scalar_one() == before
    assert (
        not (await db.execute(select(Account).where(Account.kind == "card", Account.user_id == user_id)))
        .scalars()
        .all()
    )


# --------------------------------------------------------------------------- references, notifications, trips


async def test_two_cards_sharing_the_creditor_iban_are_told_apart_by_the_payment_reference(db, user_id):
    bank = await make_bank(db, user_id)
    other = "000000000099999999999999999"
    cards = []
    for name, digits, ref in (("Card one", "1111", QRR), ("Card two", "2222", other)):
        cards.append(
            await make_account(
                db, user_id, name=name, kind="card", iban=None, card_last4=digits, institution="viseca",
                settlement_account_id=bank.id,
                settlement_match={"counterparty_ibans": [PAYEE], "references": [ref], "bills": True},
            )
        )  # fmt: skip
    await run_import(
        db, user_id, camt([pay("2026-03-06", "-100.00", "P2")], start="2026-03-01", end="2026-03-31", opening=None),
        account_id=bank.id,
    )  # fmt: skip
    owners = {
        c.name: (await db.execute(select(CardStatement).where(CardStatement.card_account_id == c.id)))
        .scalars()
        .all()
        for c in cards
    }
    assert len(owners["Card one"]) == 1 and owners["Card two"] == []


async def test_a_notification_and_the_bill_line_are_one_row(db, user_id):
    from datetime import datetime

    from app.connectors.base import PushPayload
    from app.ingest import live
    from app.models.enums import ActorKind
    from app.services.actor import Actor

    bank = await make_bank(db, user_id)
    await run_import(db, user_id, bank_file(), account_id=bank.id)
    await run_import(db, user_id, pdf(bill_march()), "march.pdf")
    card = await card_of(db, user_id)
    note = PushPayload(
        source="viseca_push", app="ch.viseca.one", title="Transaction successful",
        text="Example Kiosk charged CHF 10.00 to your Visa • • • • 7777.",
        posted_at=datetime(2026, 4, 5, 9, 0, tzinfo=UTC), event_id="n1",
    )  # fmt: skip
    result = await live.ingest_push(db, Actor(kind=ActorKind.INGEST, user_id=user_id), note)
    assert result.notification.status == "pending_created" and result.notification.account_id == card.id
    await run_import(db, user_id, pdf(bill_april()), "april.pdf")
    kiosk = [r for r in await live_rows(db, card.id) if r.amount == D("-10.00")]
    assert len(kiosk) == 1 and kiosk[0].status == "booked" and kiosk[0].source == "viseca_pdf"
    assert kiosk[0].import_batch_id is not None and kiosk[0].merge_log  # merged into the pending row


async def test_card_lines_in_the_trips_currency_and_dates_join_the_trip(db, user_id):
    from app.models.categorization import Category
    from app.services import trips

    purchases = [
        vt.Purchase(f"{day:02d}.04.26", f"{day + 1:02d}.04.26", f"Example Mart {day}, ANSAN-SI KR", D("10.00"), None,
                    ("KRW", "16'000.00", "0.000625", f"{day:02d}.04.26"))
        for day in range(1, 7)
    ]  # fmt: skip
    bill = vt.Bill(
        bill_date="14.04.2026", previous_date="14.03.26", previous_total=D("0.00"), payments=[], fees=[],
        purchases=purchases,
    )  # fmt: skip
    await run_import(db, user_id, pdf(bill), "korea.pdf")
    card = await card_of(db, user_id)
    candidates = await trips.detect_candidates(db, user_id)
    assert len(candidates) == 1 and candidates[0]["currency"] == "KRW" and candidates[0]["count"] == 6
    core = [
        p for p in await trips.preview(db, user_id, date(2026, 4, 1), date(2026, 4, 8), "KRW") if p["core"]
    ]
    assert len(core) == 6
    trip = await trips.create_trip(
        db, user_id, name="Korea", start=date(2026, 4, 1), end=date(2026, 4, 8),
        transaction_ids=candidates[0]["transaction_ids"],
    )  # fmt: skip
    assert trip["count"] == 6 and trip["total"] == D("60.00")
    assert all(r.trip_id for r in await live_rows(db, card.id) if r.original_currency == "KRW")
    travel = (
        await db.execute(select(Category).where(Category.user_id == user_id, Category.name == "Travel"))
    ).scalar_one()
    assert {r.category_id for r in await live_rows(db, card.id) if r.trip_id} == {travel.id}
    april = await stats_service.monthly_stats(db, user_id, 2026, 4)
    assert april["summary"]["expenses"] == 0  # the trip stays out of the everyday figures


# --------------------------------------------------------------------------- the card gap note


async def test_the_gap_note_lists_unbilled_months_and_drops_them_when_the_bill_arrives(db, user_id):
    from app.services import card_gap_summary

    bank = await make_bank(db, user_id)
    await run_import(db, user_id, bank_file(), account_id=bank.id)
    await run_import(db, user_id, pdf(bill_march()), "march.pdf")
    card = await card_of(db, user_id)
    before = dict(await card_gap_summary.not_itemised_by_month(db, user_id))
    placeholders = [
        r for r in await live_rows(db, card.id) if r.source == "derived" and r.kind == "adjustment"
    ]
    assert before and sum(before.values()) == sum((-r.amount for r in placeholders if r.amount < 0), D(0))
    assert "2026-04" not in before  # the April payment pays what the March bill closed with
    assert before.get("2026-05") == D("30.00")  # the May payment paid for spending no bill shows yet

    await run_import(db, user_id, pdf(bill_april()), "april.pdf")
    after = dict(await card_gap_summary.not_itemised_by_month(db, user_id))
    assert "2026-04" not in after  # the bill itemises April: the note goes away


async def test_the_gap_note_is_per_user_and_endpoint_lists_it(db, auth_client):
    bank = await make_bank(db, auth_client.user.id)
    await run_import(db, auth_client.user.id, bank_file(), account_id=bank.id)
    await run_import(db, auth_client.user.id, pdf(bill_march()), "march.pdf")
    rows = (await auth_client.get("/api/dashboard/card-gaps")).json()
    assert {"month": "2026-05", "amount": 30.0} in rows
    assert all(r["month"] != "2026-04" for r in rows)  # April's payment paid the March bill


# --------------------------------------------------------------------------- payments after the last bill


def big_bill() -> vt.Bill:
    """One purchase and nothing else: the bill closes with 1500.00 owed."""
    return vt.Bill(
        bill_date="14.03.2026",
        previous_date="14.02.26",
        previous_total=D("0.00"),
        payments=[],
        fees=[],
        purchases=[vt.Purchase("20.02.26", "21.02.26", "Example Grocer, Zurich CH", D("1500.00"))],
    )


def pays(*items: tuple[str, str]) -> bytes:
    return camt(
        [pay(day, amount, f"Q{n}") for n, (day, amount) in enumerate(items, start=1)],
        start="2026-01-01",
        end="2026-06-30",
        opening=None,
    )


async def owed(db, card_id) -> Decimal:
    """What the card's ledger says is owed (negative), the way a balance is taken: opening plus live rows."""
    card = await db.get(Account, card_id)
    return (card.opening_balance or D("0")) + sum((r.amount for r in await live_rows(db, card_id)), D("0"))


async def placeholder_amounts(db, card_id) -> list[Decimal]:
    return sorted(
        r.amount
        for r in await live_rows(db, card_id)
        if r.source == "derived" and r.kind == "adjustment" and (r.external_ref or "").startswith("gap:")
    )


async def test_payments_after_the_last_bill_pay_what_is_owed_and_need_no_placeholder(db, user_id):
    bank = await make_bank(db, user_id)
    await run_import(
        db, user_id, pays(("2026-03-20", "-900.00"), ("2026-04-02", "-600.00")), account_id=bank.id
    )
    await run_import(db, user_id, pdf(big_bill()), "big.pdf")
    card = await card_of(db, user_id)
    assert await placeholder_amounts(db, card.id) == []
    assert await owed(db, card.id) == D("0.00")
    # the same end state when the bill arrives first
    other = "00000000-0000-4000-8000-0000000000b2"
    await ensure_user(db, other)
    bank2 = await make_account(
        db, other, name="Bank", opening_balance=D("1000.00"), opening_balance_date=date(2026, 1, 1)
    )
    await run_import(db, other, pdf(big_bill()), "big.pdf")
    await run_import(
        db, other, pays(("2026-03-20", "-900.00"), ("2026-04-02", "-600.00")), account_id=bank2.id
    )
    card2 = await card_of(db, other)
    assert await placeholder_amounts(db, card2.id) == []
    assert await owed(db, card2.id) == D("0.00")


async def test_a_payment_beyond_what_is_owed_gets_a_placeholder_for_the_excess_only(db, user_id):
    bank = await make_bank(db, user_id)
    await run_import(db, user_id, pays(("2026-03-20", "-2000.00")), account_id=bank.id)
    await run_import(db, user_id, pdf(big_bill()), "big.pdf")
    card = await card_of(db, user_id)
    assert await placeholder_amounts(db, card.id) == [D("-500.00")]  # 2000.00 - 1500.00
    assert await owed(db, card.id) == D("0.00")


async def test_a_payment_pays_only_what_the_earlier_payments_left_owed(db, user_id):
    bank = await make_bank(db, user_id)
    await run_import(
        db, user_id, pays(("2026-03-20", "-1000.00"), ("2026-04-02", "-1000.00")), account_id=bank.id
    )
    await run_import(db, user_id, pdf(big_bill()), "big.pdf")
    card = await card_of(db, user_id)
    # the first pays 1000.00 of 1500.00; the second pays the remaining 500.00 and 500.00 is unknown
    assert await placeholder_amounts(db, card.id) == [D("-500.00")]
    assert await owed(db, card.id) == D("0.00")


async def test_a_card_with_no_bill_and_no_purchases_keeps_the_full_placeholder_per_payment(db, user_id):
    bank = await make_bank(db, user_id)
    await run_import(db, user_id, bank_file(), account_id=bank.id)
    card = await make_account(
        db, user_id, name="Manual card", kind="card", iban=None, institution="viseca", opening_balance=D("0"),
        opening_balance_date=date(2026, 1, 1),
    )  # fmt: skip
    await card_statements.configure_settlement(
        db, user_id, card.id, settlement_account_id=bank.id, counterparty_ibans=[PAYEE], bills=True
    )
    assert await placeholder_amounts(db, card.id) == sorted(
        -D(a) for a in ("80.00", "100.00", "62.00", "30.00")
    )
    assert await owed(db, card.id) == D("0.00")


async def test_a_payment_between_two_bills_keeps_the_full_placeholder_and_each_bill_adds_up(db, user_id):
    bank = await make_bank(db, user_id)
    may = vt.Bill(
        bill_date="14.05.2026",
        previous_date="14.04.26",
        previous_total=D("0.00"),
        payments=[],
        fees=[],
        purchases=[vt.Purchase("01.05.26", "02.05.26", "Example Kiosk, Bern CH", D("10.00"))],
    )
    await run_import(db, user_id, pays(("2026-04-02", "-1500.00")), account_id=bank.id)
    await run_import(db, user_id, pdf(big_bill()), "big.pdf")
    await run_import(db, user_id, pdf(may), "may.pdf")
    card = await card_of(db, user_id)
    batches = (
        (
            await db.execute(
                select(ImportBatch).where(ImportBatch.account_id == card.id).order_by(ImportBatch.period_end)
            )
        )
        .scalars()
        .all()
    )
    # bills a month apart do not touch, so the second is a "gap" batch; each one still adds up by itself
    assert [b.reconciliation for b in batches] == ["balanced", "gap"]
    assert [(b.opening_balance, b.closing_balance) for b in batches] == [
        (D("0.00"), D("-1500.00")),
        (D("0.00"), D("-10.00")),
    ]
    assert D("-1500.00") in await placeholder_amounts(db, card.id)  # the payment between the bills
    fills = [r for r in await live_rows(db, card.id) if (r.external_ref or "").startswith("gapfill:")]
    assert [r.amount for r in fills] == [D("1500.00")]  # the gap row puts the ledger on May's opening 0.00
    assert await owed(db, card.id) == D("-10.00")
