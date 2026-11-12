"""Card settlement (plan B.6): purchases count on their day, the bank's bill payment never counts, the
card's owed balance is exact, and each bill is checked against the purchases it covers.

Every name, amount and account number here is invented.
"""

from __future__ import annotations

import asyncio
import itertools
import uuid
from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.core import clock
from app.ingest import settle
from app.models.account import Account
from app.models.categorization import Category
from app.models.ledger import CardStatement, Transaction
from app.models.user import User
from app.services import accounts, card_statements, review, transaction_service
from app.services import stats as stats_service
from tests.ingest.helpers import camt, entry, make_account, run_import

D = Decimal
HEADER = "TransactionId;Date;Amount;Currency;MerchantName;MerchantPlace;Details;StateType;OriginalAmount;OriginalCurrency;Type"
BILL_TEXT = "Viseca Card Services Kreditkartenabrechnung"


def card_csv(rows: list[tuple[Any, ...]]) -> bytes:
    """Rows of `(id, dd/mm/yyyy, amount, merchant, details, state, original_amount, original_currency)`.
    Viseca signs purchases positive and payments negative."""
    out = [HEADER]
    for row in rows:
        ref, day, amount, merchant, *rest = row
        details = rest[0] if len(rest) > 0 else ""
        state = rest[1] if len(rest) > 1 else "BOOKED"
        orig, orig_ccy = (rest[2], rest[3]) if len(rest) > 3 else ("", "")
        out.append(f"{ref};{day};{amount};CHF;{merchant};Zurich;{details};{state};{orig};{orig_ccy};Purchase")
    return ("\n".join(out) + "\n").encode()


FEB = [
    ("TX1", "10/02/2026", "100.00", "Example Grocer"),
    ("TX2", "20/02/2026", "50.00", "Example Shop"),
    ("TX3", "25/02/2026", "25.50", "Example Cafe"),
]
PAYMENT = ("P1", "06/03/2026", "-175.50", "Viseca Bill Payment", "Ihre Zahlung")
FEB_WITH_PAYMENT = [*FEB, PAYMENT]
BILL_FEB = entry("2026-03-05", "-175.50", BILL_TEXT, ref="B1")


def bank_file(*entries: dict[str, Any], start: str = "2026-03-01", end: str = "2026-03-31") -> bytes:
    return camt(list(entries), start=start, end=end, opening=None)


async def setup(db: AsyncSession, user_id: str, *, settlement: bool = True) -> tuple[Account, Account]:
    bank = await make_account(db, user_id, name="Main bank")
    card = await make_account(
        db,
        user_id,
        name="Example card",
        kind="card",
        iban=None,
        institution="viseca",
        settlement_account_id=bank.id if settlement else None,
    )
    return bank, card


async def import_card(db, user_id, card, rows, name="card.csv"):
    return await run_import(
        db, user_id, card_csv(rows), name, account_id=card.id, connector_code="viseca_csv"
    )


async def import_bank(db, user_id, data, name="bank.xml"):
    return await run_import(db, user_id, data, name)


async def statements(db: AsyncSession, card: Account) -> list[CardStatement]:
    return list(
        (
            await db.execute(
                select(CardStatement)
                .where(CardStatement.card_account_id == card.id)
                .order_by(CardStatement.bill_date)
                .execution_options(populate_existing=True)
            )
        )
        .scalars()
        .all()
    )


async def txns(db: AsyncSession, account: Account, **where: Any) -> list[Transaction]:
    q = select(Transaction).where(Transaction.account_id == account.id)
    for key, value in where.items():
        q = q.where(getattr(Transaction, key) == value)
    return list(
        (await db.execute(q.order_by(Transaction.date, Transaction.amount, Transaction.id))).scalars()
    )


async def owed(db, user_id, card) -> D:
    return (await accounts.card_owed(db, user_id, await db.get(Account, card.id, populate_existing=True)))[
        "owed"
    ]


async def month(db, user_id, y, m) -> dict[str, Any]:
    return (await stats_service.monthly_stats(db, user_id, y, m))["summary"]


async def snapshot(db, user_id, bank, card) -> dict[str, Any]:
    """Everything that must not depend on import order or on re-imports (ids left out)."""
    rows = []
    for account in (bank, card):
        for t in await txns(db, account):
            rows.append(
                (
                    account.kind,
                    t.date,
                    t.amount,
                    t.status,
                    t.kind,
                    t.source,
                    t.card_statement_id is not None,
                    t.transfer_peer_id is not None,
                )
            )
    sts = [
        (s.bill_date, s.amount_due, s.items_total, s.status, s.difference, s.covered_from, s.covered_to)
        for s in await statements(db, card)
    ]
    return {
        "rows": sorted(rows, key=repr),
        "statements": sts,
        "owed": await accounts.card_owed(db, user_id, await db.get(Account, card.id, populate_existing=True)),
        "bank": await accounts.available_balance(
            db, user_id, await db.get(Account, bank.id, populate_existing=True)
        ),
        "feb": await month(db, user_id, 2026, 2),
        "mar": await month(db, user_id, 2026, 3),
        "apr": await month(db, user_id, 2026, 4),
    }


# --------------------------------------------------------------------------- pure


def test_prefix_walk_takes_the_largest_exact_prefix():
    amounts = [D("-100"), D("-80"), D("80"), D("-5")]
    cover = settle.walk_prefix_sums(amounts, D("100"))
    assert cover.matched_count == 3  # the purchase and its refund stay together
    assert settle.walk_prefix_sums(amounts, D("105")).matched_count == 4
    none = settle.walk_prefix_sums(amounts, D("103"))
    assert none.matched_count == 0 and none.closest_total == D("100") and none.closest_count == 3


def test_prefix_walk_is_exact_decimal():
    cover = settle.walk_prefix_sums([D("-0.10"), D("-0.20")], D("0.30"))
    assert cover.matched_count == 2


# --------------------------------------------------------------------------- the owner's rule


async def test_bill_marked_settlement_not_spending(db, user_id):
    """The monthly stats are unchanged by the bill payment; both legs are settlement rows."""
    bank, card = await setup(db, user_id)
    await import_card(db, user_id, card, FEB)
    before = {m: await month(db, user_id, 2026, m) for m in (2, 3)}
    assert before[2]["expenses"] == D("175.50") and before[3]["expenses"] == 0

    report = await import_bank(db, user_id, bank_file(BILL_FEB))
    assert report.statements[0].bills_linked == 1 and report.statements[0].bills_mismatched == 0

    [bill] = await txns(db, bank)
    assert bill.kind == "settlement" and bill.category_id is None and bill.transfer_peer_id is not None
    after = {m: await month(db, user_id, 2026, m) for m in (2, 3)}
    assert after == before
    assert after[3]["income"] == 0 and after[3]["txn_count"] == 0
    [stand_in] = await txns(db, card, kind="settlement")
    assert stand_in.kind == "settlement" and stand_in.id == bill.transfer_peer_id


async def test_purchase_counts_on_purchase_date(db, user_id):
    """A February purchase is February spending in its category even though the bill is paid in March."""
    bank, card = await setup(db, user_id)
    groceries = Category(user_id=user_id, name="Groceries", type="expense")
    db.add(groceries)
    await db.flush()
    await import_card(db, user_id, card, FEB)
    for row in await txns(db, card, merchant="Example Grocer"):
        row.category_id, row.category_source = groceries.id, "user"
    await db.flush()
    await import_bank(db, user_id, bank_file(BILL_FEB))
    feb = await stats_service.monthly_stats(db, user_id, 2026, 2)
    mar = await stats_service.monthly_stats(db, user_id, 2026, 3)
    assert feb["summary"]["expenses"] == D("175.50")
    assert {c["name"]: c["total"] for c in feb["categories"]}["Groceries"] == D("100.00")
    assert mar["summary"]["expenses"] == 0 and mar["categories"] == []
    assert {d["date"] for d in feb["daily_spend"]} == {"2026-02-10", "2026-02-20", "2026-02-25"}


async def test_each_purchase_counts_once_in_a_month_with_the_previous_bill(db, user_id):
    """March holds March purchases and the payment of the February bill: spending is the March
    purchases only, every purchase exactly once over the two months."""
    bank, card = await setup(db, user_id)
    march = [
        ("TX4", "03/03/2026", "40.00", "Example Kiosk"),
        ("TX5", "12/03/2026", "60.00", "Example Bakery"),
    ]
    await import_card(db, user_id, card, [*FEB_WITH_PAYMENT, *march])
    await import_bank(
        db, user_id, bank_file(BILL_FEB, entry("2026-03-15", "-20.00", "Example Gym", ref="G1"))
    )
    feb, mar = await month(db, user_id, 2026, 2), await month(db, user_id, 2026, 3)
    assert feb["expenses"] == D("175.50")
    assert mar["expenses"] == D("120.00")  # 40 + 60 on the card, 20 at the gym; the bill is not here
    assert feb["expenses"] + mar["expenses"] == D("175.50") + D("40") + D("60") + D("20")


async def test_derived_leg_keeps_owed_correct_before_csv(db, user_id):
    bank, card = await setup(db, user_id)
    await import_card(db, user_id, card, FEB)
    assert await owed(db, user_id, card) == D("175.50")
    await import_bank(db, user_id, bank_file(BILL_FEB))
    assert await owed(db, user_id, card) == 0
    [stand_in] = await txns(db, card, kind="settlement")
    assert stand_in.status == "pending" and stand_in.source == "derived"
    assert stand_in.amount == D("175.50") and stand_in.date == date(2026, 3, 5)
    assert stand_in.external_ref == f"bill:{(await txns(db, bank))[0].id}"
    [bill] = await statements(db, card)
    assert bill.status == "matched" and bill.card_payment_transaction_id == stand_in.id


async def test_real_payment_row_merges_into_derived_leg(db, user_id):
    bank, card = await setup(db, user_id)
    await import_card(db, user_id, card, FEB)
    await import_bank(db, user_id, bank_file(BILL_FEB))
    [stand_in] = await txns(db, card, kind="settlement")
    report = await import_card(db, user_id, card, FEB_WITH_PAYMENT, "card2.csv")

    credits = await txns(db, card, kind="settlement")
    assert [c.id for c in credits] == [stand_in.id]  # replaced in place: same row, one credit
    real = credits[0]
    assert real.status == "booked" and real.source == "viseca_csv" and real.external_ref == "P1"
    assert real.date == date(2026, 3, 6) and real.booking_date == date(2026, 3, 6)
    assert real.transfer_peer_id == (await txns(db, bank))[0].id
    assert await owed(db, user_id, card) == 0
    assert report.statements[0].rows_merged == 1 and report.statements[0].rows_inserted == 0
    [bill] = await statements(db, card)
    assert bill.card_payment_transaction_id == real.id and bill.status == "matched"


async def test_prefix_sum_matches_exact_bill(db, user_id):
    """Purchases made after the statement date but before the bill's debit belong to the next bill."""
    bank, card = await setup(db, user_id)
    later = [("TX4", "03/03/2026", "40.00", "Example Kiosk")]
    await import_card(db, user_id, card, [*FEB, *later])
    await import_bank(db, user_id, bank_file(BILL_FEB))
    [bill] = await statements(db, card)
    assert bill.status == "matched" and bill.difference == 0 and bill.items_total == D("175.50")
    assert (bill.covered_from, bill.covered_to) == (date(2026, 2, 10), date(2026, 2, 25))
    covered = {t.external_ref for t in await txns(db, card) if t.card_statement_id}
    assert covered == {"TX1", "TX2", "TX3"}


async def test_refund_pair_stays_together(db, user_id):
    bank, card = await setup(db, user_id)
    rows = [
        ("TX1", "10/02/2026", "100.00", "Example Grocer"),
        ("TX2", "27/02/2026", "80.00", "Example Shop"),
        ("TX3", "28/02/2026", "-80.00", "Example Shop", "Refund"),
    ]
    await import_card(db, user_id, card, rows)
    await import_bank(db, user_id, bank_file(entry("2026-03-05", "-100.00", BILL_TEXT, ref="B1")))
    [bill] = await statements(db, card)
    assert bill.status == "matched" and bill.items_total == D("100.00")
    assert {t.external_ref for t in await txns(db, card) if t.card_statement_id == bill.id} == {
        "TX1",
        "TX2",
        "TX3",
    }


async def test_refund_reduces_spending_in_its_category(db, user_id):
    bank, card = await setup(db, user_id)
    shop = Category(user_id=user_id, name="Shopping", type="expense")
    db.add(shop)
    await db.flush()
    await import_card(
        db,
        user_id,
        card,
        [
            ("TX1", "10/02/2026", "100.00", "Example Shop"),
            ("TX2", "20/02/2026", "-30.00", "Example Shop", "Refund"),
        ],
    )
    for row in await txns(db, card):
        row.category_id, row.category_source = shop.id, "user"
    await db.flush()
    feb = await stats_service.monthly_stats(db, user_id, 2026, 2)
    assert feb["summary"]["expenses"] == D("70.00") and feb["summary"]["income"] == 0
    assert {c["name"]: c["total"] for c in feb["categories"]} == {"Shopping": D("70.00")}


async def test_refund_reduces_a_budget(db, user_id):
    from app.models.planning import Budget
    from app.services import budget_service

    bank, card = await setup(db, user_id)
    shop = Category(user_id=user_id, name="Shopping", type="expense")
    db.add(shop)
    await db.flush()
    today = clock.today()
    await import_card(
        db,
        user_id,
        card,
        [
            ("TX1", f"{today.day:02d}/{today.month:02d}/{today.year}", "100.00", "Example Shop"),
            ("TX2", f"{today.day:02d}/{today.month:02d}/{today.year}", "-30.00", "Example Shop", "Refund"),
        ],
    )
    for row in await txns(db, card):
        row.category_id, row.category_source = shop.id, "user"
    db.add(
        Budget(
            user_id=user_id,
            name="Shop",
            category_id=shop.id,
            amount=D("200"),
            period="monthly",
            start_date=date(2020, 1, 1),
        )
    )
    await db.flush()
    [budget] = await budget_service.list_budgets(db, user_id)
    assert budget.spent == D("70.00")


async def test_mismatch_when_csv_missing_then_matched_after_import(db, user_id):
    bank, card = await setup(db, user_id)
    await import_bank(db, user_id, bank_file(BILL_FEB))
    [bill] = await statements(db, card)
    assert bill.status == "mismatch" and bill.difference == D("175.50") and bill.items_total == 0
    queue = await review.get_queue(db, user_id)
    [item] = [i for i in queue.items if i.kind == "card_statement"]
    assert item.reason == "bill_mismatch" and item.difference == D("175.50")
    assert item.detail["cause"] == "card_items_missing" and item.actions == ["resolve"]
    # the stand-in already pays the (so far unknown) purchases
    assert await owed(db, user_id, card) == D("-175.50")

    await import_card(db, user_id, card, FEB)
    [bill] = await statements(db, card)
    assert bill.status == "matched" and bill.difference == 0
    assert await owed(db, user_id, card) == 0
    assert not [i for i in (await review.get_queue(db, user_id)).items if i.kind == "card_statement"]


async def test_incomplete_csv_explains_the_cause(db, user_id):
    bank, card = await setup(db, user_id)
    await import_card(db, user_id, card, FEB[:2])
    await import_bank(db, user_id, bank_file(BILL_FEB))
    [bill] = await statements(db, card)
    assert bill.status == "mismatch" and bill.difference == D("25.50") and bill.items_total == D("150.00")
    view = await card_statements.statement_view(db, user_id, bill)
    assert view["explanation"]["cause"] == "card_csv_incomplete"
    assert view["explanation"]["last_item_date"] == "2026-02-20"
    assert all(
        t.card_statement_id is None for t in await txns(db, card)
    )  # nothing assigned, nothing adjusted


async def test_two_cards_same_pattern_flags_review(db, user_id):
    bank, card = await setup(db, user_id)
    second = await make_account(
        db,
        user_id,
        name="Second card",
        kind="card",
        iban=None,
        institution="viseca",
        settlement_account_id=bank.id,
    )
    await import_bank(db, user_id, bank_file(BILL_FEB))
    [bill] = await txns(db, bank)
    assert bill.kind == "settlement" and bill.needs_review and bill.review_reason == "settlement_ambiguous"
    assert len(await statements(db, card)) == 1 and not await statements(db, second)  # oldest card wins
    queue = await review.get_queue(db, user_id)
    assert any(i.kind == "transaction" and i.reason == "settlement_ambiguous" for i in queue.items)
    # the owner moves the bill to the other card
    [st] = await statements(db, card)
    view = await card_statements.resolve(db, user_id, st.id, card_account_id=second.id)
    assert view["card_account_id"] == second.id
    assert not await statements(db, card) and len(await statements(db, second)) == 1
    assert not (await txns(db, bank))[0].needs_review
    assert await owed(db, user_id, card) == 0 and await owed(db, user_id, second) == D("-175.50")


async def test_reimport_creates_no_second_bill(db, user_id):
    bank, card = await setup(db, user_id)
    data = bank_file(BILL_FEB)
    await import_card(db, user_id, card, FEB)
    await import_bank(db, user_id, data)
    again = await import_bank(db, user_id, data)
    assert again.duplicate_file
    overlap = await import_bank(
        db, user_id, bank_file(BILL_FEB, start="2026-02-15", end="2026-04-15"), "overlap.xml"
    )
    assert overlap.statements[0].rows_duplicate == 1 and overlap.statements[0].bills_linked == 0
    assert len(await statements(db, card)) == 1
    assert len(await txns(db, card, kind="settlement")) == 1
    assert len(await txns(db, bank)) == 1


async def test_unrelated_debit_is_not_a_bill(db, user_id):
    bank, card = await setup(db, user_id)
    await import_bank(
        db, user_id, bank_file(entry("2026-03-05", "-50.00", "Example Landlord rent", ref="R1"))
    )
    assert not await statements(db, card)
    [row] = await txns(db, bank)
    assert row.kind == "regular"
    assert not await txns(db, card)


async def test_pending_bank_row_becomes_a_bill_when_the_statement_books_it(db, user_id):
    from tests.ingest.helpers import add_pending

    bank, card = await setup(db, user_id)
    pending = await add_pending(db, user_id, bank.id, date(2026, 3, 5), "-175.50", merchant="Pending")
    assert not await statements(db, card)
    await import_bank(db, user_id, bank_file(BILL_FEB))
    [bill] = await txns(db, bank)
    assert bill.id == pending.id and bill.kind == "settlement"
    assert len(await statements(db, card)) == 1


async def test_custom_patterns_and_iban_live_on_the_card(db, user_id):
    bank, card = await setup(db, user_id)
    card.institution = None  # no connector defaults
    card.settlement_match = {
        "patterns": ["example issuer"],
        "counterparty_ibans": ["CH99 0000 0000 0000 0000 0"],
    }
    await db.flush()
    await import_bank(
        db,
        user_id,
        bank_file(
            entry("2026-03-05", "-10.00", "Example Issuer monthly", ref="B1"),
            entry("2026-03-06", "-20.00", "Viseca Card Services", ref="B2"),
        ),
    )
    amounts = sorted(s.amount_due for s in await statements(db, card))
    assert amounts == [D("10.00")]  # the default pattern does not apply once patterns are configured


async def test_settlement_rescan_after_configuring_the_card(db, user_id):
    bank, card = await setup(db, user_id, settlement=False)
    await import_card(db, user_id, card, FEB)
    await import_bank(db, user_id, bank_file(BILL_FEB))
    assert not await statements(db, card) and (await txns(db, bank))[0].kind == "regular"
    updated = await card_statements.configure_settlement(db, user_id, card.id, settlement_account_id=bank.id)
    assert updated.settlement_account_id == bank.id
    [bill] = await statements(db, card)
    assert bill.status == "matched" and await owed(db, user_id, card) == 0


# --------------------------------------------------------------------------- hard cases


async def test_two_months_in_sequence(db, user_id):
    bank, card = await setup(db, user_id)
    march = [
        ("TX4", "03/03/2026", "40.00", "Example Kiosk"),
        ("TX5", "12/03/2026", "60.00", "Example Bakery"),
        ("TX6", "28/03/2026", "10.00", "Example Cafe"),
    ]
    await import_card(db, user_id, card, [*FEB_WITH_PAYMENT, *march])
    await import_bank(db, user_id, bank_file(BILL_FEB))
    assert await owed(db, user_id, card) == D("110.00")
    april = bank_file(
        entry("2026-04-05", "-110.00", BILL_TEXT, ref="B2"), start="2026-04-01", end="2026-04-30"
    )
    await import_bank(db, user_id, april, "april.xml")
    first, second = await statements(db, card)
    assert (first.status, first.amount_due) == ("matched", D("175.50"))
    assert (second.status, second.amount_due, second.items_total) == ("matched", D("110.00"), D("110.00"))
    assert (second.covered_from, second.covered_to) == (date(2026, 3, 3), date(2026, 3, 28))
    assert await owed(db, user_id, card) == 0  # the stand-in for the April bill pays it
    assert len(await txns(db, card, kind="settlement")) == 2


async def test_bill_covering_purchases_across_a_month_boundary(db, user_id):
    bank, card = await setup(db, user_id)
    rows = [
        ("TX1", "20/02/2026", "30.00", "Example Grocer"),
        ("TX2", "28/02/2026", "20.00", "Example Shop"),
        ("TX3", "02/03/2026", "10.00", "Example Cafe"),
        ("TX4", "09/03/2026", "5.00", "Example Kiosk"),  # after the statement date: next bill
    ]
    await import_card(db, user_id, card, rows)
    await import_bank(db, user_id, bank_file(entry("2026-03-10", "-60.00", BILL_TEXT, ref="B1")))
    [bill] = await statements(db, card)
    assert bill.status == "matched" and (bill.covered_from, bill.covered_to) == (
        date(2026, 2, 20),
        date(2026, 3, 2),
    )
    feb, mar = await month(db, user_id, 2026, 2), await month(db, user_id, 2026, 3)
    assert (feb["expenses"], mar["expenses"]) == (D("50.00"), D("15.00"))  # each purchase once, by its date


async def test_foreign_currency_purchase(db, user_id):
    bank, card = await setup(db, user_id)
    rows = [
        ("TX1", "10/02/2026", "100.00", "Example Hotel", "", "BOOKED", "92.00", "EUR"),
        ("TX2", "11/02/2026", "10.00", "Example Cafe"),
    ]
    await import_card(db, user_id, card, rows)
    [hotel] = await txns(db, card, merchant_raw="Example Hotel")
    assert (
        hotel.amount == D("-100.00")
        and hotel.original_amount == D("-92.00")
        and hotel.original_currency == "EUR"
    )
    await import_bank(db, user_id, bank_file(entry("2026-03-05", "-110.00", BILL_TEXT, ref="B1")))
    [bill] = await statements(db, card)
    assert bill.status == "matched" and bill.items_total == D("110.00")
    assert (await month(db, user_id, 2026, 2))["expenses"] == D("110.00")  # account currency, not EUR


async def test_partial_payment_is_a_remaining_balance_and_a_flagged_difference(db, user_id):
    bank, card = await setup(db, user_id)
    await import_card(db, user_id, card, FEB)
    await import_bank(db, user_id, bank_file(entry("2026-03-05", "-120.00", BILL_TEXT, ref="B1")))
    [bill] = await statements(db, card)
    assert bill.status == "mismatch" and bill.items_total == D("100.00") and bill.difference == D("20.00")
    assert await owed(db, user_id, card) == D("55.50")
    view = await card_statements.statement_view(db, user_id, bill)
    assert view["explanation"]["cause"] == "partial_payment_or_extra_items"
    assert (await month(db, user_id, 2026, 3))["expenses"] == 0
    # the card CSV brings the real (partial) payment: it replaces the stand-in, owed stays 55.50
    await import_card(
        db,
        user_id,
        card,
        [*FEB, ("P1", "06/03/2026", "-120.00", "Viseca Bill Payment", "Ihre Zahlung")],
        "c2.csv",
    )
    assert await owed(db, user_id, card) == D("55.50") and len(await txns(db, card, kind="settlement")) == 1
    # accepting it assigns the closest purchases and records the decision
    view = await card_statements.resolve(db, user_id, bill.id)
    assert view["status"] == "manual" and view["difference"] == D("20.00")


async def test_payment_of_another_amount_than_the_bill_is_flagged_not_doubled(db, user_id):
    bank, card = await setup(db, user_id)
    await import_card(db, user_id, card, FEB)
    await import_bank(db, user_id, bank_file(BILL_FEB))
    await import_card(
        db,
        user_id,
        card,
        [*FEB, ("P1", "06/03/2026", "-175.00", "Viseca Bill Payment", "Ihre Zahlung")],
        "c2.csv",
    )
    real = [t for t in await txns(db, card, kind="settlement") if t.source == "viseca_csv"]
    assert len(real) == 1 and real[0].needs_review and real[0].review_reason == "payment_amount_differs"


async def test_pending_purchases_show_separately_in_owed(db, user_id):
    from tests.ingest.helpers import add_pending

    bank, card = await setup(db, user_id)
    await import_card(db, user_id, card, FEB)
    await add_pending(
        db, user_id, card.id, date(2026, 2, 27), "-12.00", merchant="Example Fuel", source="viseca_push"
    )
    [row] = [a for a in await accounts.list_accounts_with_balances(db, user_id) if a["id"] == card.id]
    assert (
        row["owed"] == D("187.50")
        and row["owed_pending"] == D("12.00")
        and row["owed_confirmed"] == D("175.50")
    )
    assert row["settlement_account_id"] == bank.id
    bank_row = next(a for a in await accounts.list_accounts_with_balances(db, user_id) if a["id"] == bank.id)
    assert bank_row["owed"] is None


async def test_deleting_the_bank_bill_releases_the_card_and_restoring_relinks(db, user_id):
    bank, card = await setup(db, user_id)
    await import_card(db, user_id, card, FEB)
    await import_bank(db, user_id, bank_file(BILL_FEB))
    [bill_row] = await txns(db, bank)
    before = await snapshot(db, user_id, bank, card)

    await transaction_service.delete_transaction(db, user_id, bill_row.id)
    assert not await statements(db, card)
    assert await owed(db, user_id, card) == D("175.50")  # the stand-in no longer pays
    assert all(t.card_statement_id is None for t in await txns(db, card))
    assert [t.status for t in await txns(db, card, kind="settlement")] == ["void"]

    await review.restore_transaction(db, user_id, bill_row.id)
    after = await snapshot(db, user_id, bank, card)
    assert after == before  # the voided stand-in was revived: nothing is left over, nothing doubled
    assert len(await txns(db, card, kind="settlement")) == 1


async def test_deleting_a_matched_purchase_reverifies_the_bill(db, user_id):
    bank, card = await setup(db, user_id)
    await import_card(db, user_id, card, FEB)
    await import_bank(db, user_id, bank_file(BILL_FEB))
    [tx3] = await txns(db, card, external_ref="TX3")
    await transaction_service.delete_transaction(db, user_id, tx3.id)
    [bill] = await statements(db, card)
    assert bill.status == "mismatch" and bill.difference == D("25.50")  # never silently adjusted
    await review.restore_transaction(db, user_id, tx3.id)
    [bill] = await statements(db, card)
    assert bill.status == "matched"


async def test_void_rows_are_excluded_from_the_bill_check(db, user_id):
    bank, card = await setup(db, user_id)
    await import_card(db, user_id, card, [*FEB, ("TX9", "26/02/2026", "9.99", "Example Duplicate")])
    [dup] = await txns(db, card, external_ref="TX9")
    await transaction_service.delete_transaction(db, user_id, dup.id)
    await import_bank(db, user_id, bank_file(BILL_FEB))
    [bill] = await statements(db, card)
    assert bill.status == "matched"


# --------------------------------------------------------------------------- order independence


EXPECTED_FEB = {
    "owed": {
        "owed": D("0.00"),
        "owed_pending": D("0.00"),
        "owed_confirmed": D("0.00"),
        "owed_estimated": D("0.00"),
    },
    "statements": [
        (
            date(2026, 3, 5),
            D("175.50"),
            D("175.50"),
            "matched",
            D("0.00"),
            date(2026, 2, 10),
            date(2026, 2, 25),
        )
    ],
}


def _files() -> dict[str, Any]:
    return {
        "card": lambda tag="": ("card.csv" + tag, card_csv(FEB_WITH_PAYMENT) + tag.encode(), "card"),
        "bank": lambda tag="": ("bank.xml" + tag, bank_file(BILL_FEB) + tag.encode(), "bank"),
    }


async def _import(db, user_id, bank, card, which: str, tag: str):
    name, data, kind = _files()[which](tag)
    if kind == "card":
        return await run_import(db, user_id, data, name, account_id=card.id, connector_code="viseca_csv")
    return await run_import(db, user_id, data, name)


@pytest.mark.parametrize("order", list(itertools.permutations(["card", "bank"])))
async def test_both_import_orders_end_in_the_same_state(db, user_id, order):
    bank, card = await setup(db, user_id)
    for which in order:
        await _import(db, user_id, bank, card, which, "")
    snap = await snapshot(db, user_id, bank, card)
    assert snap["owed"] == EXPECTED_FEB["owed"]
    assert snap["statements"] == EXPECTED_FEB["statements"]
    assert snap["rows"] == sorted(
        [
            ("bank", date(2026, 3, 5), D("-175.50"), "booked", "settlement", "valiant_camt053", False, True),
            ("card", date(2026, 3, 6), D("175.50"), "booked", "settlement", "viseca_csv", False, True),
            ("card", date(2026, 2, 10), D("-100.00"), "booked", "regular", "viseca_csv", True, False),
            ("card", date(2026, 2, 20), D("-50.00"), "booked", "regular", "viseca_csv", True, False),
            ("card", date(2026, 2, 25), D("-25.50"), "booked", "regular", "viseca_csv", True, False),
        ],
        key=repr,
    )
    assert snap["feb"]["expenses"] == D("175.50") and snap["mar"]["expenses"] == 0
    assert snap["bank"] == D("-175.50")


@pytest.mark.parametrize("order", list(itertools.permutations(["card", "bank"])))
async def test_reimporting_every_file_in_every_order_changes_nothing(db, user_id, order):
    """Exact copies are refused by file hash; re-exports (other bytes, same rows) are deduplicated by
    reference. Neither changes balances, owed, bills or stats."""
    bank, card = await setup(db, user_id)
    for which in order:
        await _import(db, user_id, bank, card, which, "")
    baseline = await snapshot(db, user_id, bank, card)
    for tag in ("", " ", "  "):
        for again in itertools.permutations(["card", "bank"]):
            for which in again:
                await _import(db, user_id, bank, card, which, tag)
            assert await snapshot(db, user_id, bank, card) == baseline


# --------------------------------------------------------------------------- concurrency


@pytest_asyncio.fixture
async def committed_user(engine: AsyncEngine):
    user_id = str(uuid.uuid4())
    async with AsyncSession(engine, expire_on_commit=False) as setup_session:
        setup_session.add(
            User(id=user_id, email=f"{user_id}@example.test", password_hash="!", display_name="C")
        )
        await setup_session.commit()
    yield user_id
    async with AsyncSession(engine) as cleanup:
        await cleanup.execute(delete(User).where(User.id == user_id))
        await cleanup.commit()


async def test_bank_and_card_statements_imported_at_the_same_time(engine, committed_user):
    """The bank import writes to the card account and the card import writes to the bank row: both
    lock the linked accounts up front, so they queue instead of racing or deadlocking."""
    user_id = committed_user
    async with AsyncSession(engine, expire_on_commit=False) as s:
        bank, card = await setup(s, user_id)
        await s.commit()
        bank_id, card_id = bank.id, card.id

    async def upload(kind: str):
        async with AsyncSession(engine, expire_on_commit=False) as s:
            if kind == "card":
                return await run_import(
                    s,
                    user_id,
                    card_csv(FEB_WITH_PAYMENT),
                    "card.csv",
                    account_id=card_id,
                    connector_code="viseca_csv",
                )
            return await run_import(s, user_id, bank_file(BILL_FEB), "bank.xml")

    for _ in range(3):
        async with AsyncSession(engine) as s:  # clean slate between rounds
            await s.execute(delete(CardStatement).where(CardStatement.user_id == user_id))
            await s.execute(delete(Transaction).where(Transaction.user_id == user_id))
            from app.models.ledger import ImportBatch

            await s.execute(delete(ImportBatch).where(ImportBatch.user_id == user_id))
            await s.commit()
        results = await asyncio.gather(upload("bank"), upload("card"))
        assert all(not r.failed_statements for r in results)
        async with AsyncSession(engine, expire_on_commit=False) as s:
            sts = list(
                (await s.execute(select(CardStatement).where(CardStatement.user_id == user_id))).scalars()
            )
            credits = list(
                (
                    await s.execute(
                        select(Transaction).where(
                            Transaction.account_id == card_id, Transaction.kind == "settlement"
                        )
                    )
                ).scalars()
            )
            assert len(sts) == 1 and sts[0].status == "matched"
            assert len(credits) == 1 and credits[0].status == "booked" and credits[0].source == "viseca_csv"
            card_row = await s.get(Account, card_id)
            assert card_row is not None
            assert (await accounts.card_owed(s, user_id, card_row))["owed"] == 0


# --------------------------------------------------------------------------- legacy settlement scenarios


async def test_two_consecutive_cycles_with_purchases_between(db, user_id):
    """Ported from the old settlement tests: two bills in a row, each paid by the bank."""
    bank, card = await setup(db, user_id)
    card.settlement_match = {"patterns": ["example card issuer"]}
    await db.flush()
    jan = [("J1", "05/01/2026", "400.00", "Example Grocer"), ("J2", "20/01/2026", "600.00", "Example Shop")]
    await import_card(db, user_id, card, jan)
    first = bank_file(
        entry("2026-01-31", "-1000.00", "Example Card Issuer", ref="REF-JAN"),
        start="2026-01-01",
        end="2026-01-31",
    )
    await import_bank(db, user_id, first, "jan.xml")
    assert await owed(db, user_id, card) == 0
    feb = [
        *jan,
        ("F1", "03/02/2026", "200.00", "Example Grocer"),
        ("F2", "18/02/2026", "150.00", "Example Shop"),
    ]
    await import_card(db, user_id, card, feb, "card2.csv")
    assert await owed(db, user_id, card) == D("350.00")
    second = bank_file(
        entry("2026-02-28", "-350.00", "Example Card Issuer", ref="REF-FEB"),
        start="2026-02-01",
        end="2026-02-28",
    )
    await import_bank(db, user_id, second, "feb.xml")
    assert await owed(db, user_id, card) == 0
    sts = await statements(db, card)
    assert [(s.amount_due, s.status) for s in sts] == [(D("1000.00"), "matched"), (D("350.00"), "matched")]
    assert len(await txns(db, card, kind="settlement")) == 2  # no double counting across the cycles


async def test_reimporting_the_same_bank_file_does_not_double_settle(db, user_id):
    bank, card = await setup(db, user_id)
    await import_card(db, user_id, card, FEB)
    data = bank_file(BILL_FEB)
    await import_bank(db, user_id, data)
    again = await import_bank(db, user_id, data)
    assert again.duplicate_file and len(await txns(db, card, kind="settlement")) == 1
    assert await owed(db, user_id, card) == 0


# --------------------------------------------------------------------------- every aggregate


async def test_budgets_and_recurring_detection_ignore_settlement_rows(db, user_id):
    from app.models.planning import Budget
    from app.services import budget_service, recurring_detection

    bank, card = await setup(db, user_id)
    today = clock.today()
    day = today.replace(day=1)
    for months_back in range(4):  # four equal monthly bills: a perfect "recurring expense" if counted
        d = (day - timedelta(days=31 * months_back)).replace(day=5)
        db.add(
            Transaction(
                user_id=user_id,
                account_id=bank.id,
                status="booked",
                kind="settlement",
                date=d,
                booking_date=d,
                amount=D("-300.00"),
                currency="CHF",
                merchant="Card bill",
                description=BILL_TEXT,
                source="manual",
            )
        )
    db.add(
        Transaction(
            user_id=user_id,
            account_id=card.id,
            status="booked",
            date=today,
            booking_date=today,
            amount=D("-25.00"),
            currency="CHF",
            merchant="Example Grocer",
            source="manual",
        )
    )
    db.add(
        Budget(user_id=user_id, name="All", amount=D("1000"), period="monthly", start_date=date(2020, 1, 1))
    )
    await db.flush()
    [budget] = await budget_service.list_budgets(db, user_id)
    assert budget.spent == D("25.00")
    assert await recurring_detection.detect_recurring_expenses(db, user_id) == []


@pytest.mark.parametrize("payment_day", ["03/03/2026", "12/03/2026", "15/03/2026"])
async def test_real_payment_dated_outside_the_match_window_still_replaces_the_stand_in(
    db, user_id, payment_day
):
    """The pending match only looks 3 days after / 1 day before; the bill logic looks from 2 days
    before to 10 days after the debit (a later date is a different payment)."""
    bank, card = await setup(db, user_id)
    await import_card(db, user_id, card, FEB)
    await import_bank(db, user_id, bank_file(BILL_FEB))
    [stand_in] = await txns(db, card, kind="settlement")
    rows = [*FEB, ("P1", payment_day, "-175.50", "Viseca Bill Payment", "Ihre Zahlung")]
    report = await import_card(db, user_id, card, rows, "card2.csv")
    credits = await txns(db, card, kind="settlement")
    assert [c.id for c in credits] == [stand_in.id]  # replaced in place, whatever the date inside the window
    [credit] = credits
    assert credit.status == "booked" and credit.source == "viseca_csv" and credit.external_ref == "P1"
    assert credit.date == date(2026, 3, int(payment_day[:2]))
    assert (report.statements[0].rows_merged, report.statements[0].rows_inserted) == (1, 0)
    assert await owed(db, user_id, card) == 0
    [bill] = await statements(db, card)
    assert bill.card_payment_transaction_id == stand_in.id


async def test_a_payment_far_from_the_bill_does_not_replace_the_stand_in(db, user_id):
    bank, card = await setup(db, user_id)
    await import_card(db, user_id, card, FEB)
    await import_bank(db, user_id, bank_file(BILL_FEB))
    rows = [*FEB, ("P1", "28/03/2026", "-175.50", "Viseca Bill Payment", "Ihre Zahlung")]
    await import_card(db, user_id, card, rows, "card2.csv")
    credits = await txns(db, card, kind="settlement")
    assert sorted(c.source for c in credits) == ["derived", "viseca_csv"]  # a later payment is its own event
