"""Own investment accounts: the broker account, an IBAN rule, and the lines already imported."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select

from app.models.account import Account
from app.models.categorization import CategorizationRule, Category
from app.models.ledger import Transaction
from app.services import investments
from tests.fixtures.users import ensure_user

IBAN = "CH9300762011623852957"  # made-up
OTHER = "CH5604835012345678009"


async def _setup(db, user_id: str):
    await ensure_user(db, user_id)
    bank = Account(user_id=user_id, name="Bank", kind="bank", currency="CHF")
    db.add(bank)
    db.add(Category(user_id=user_id, name="Transfer", type="transfer"))
    await db.flush()
    rows = []
    for d, iban, amount in [
        (date(2026, 3, 6), IBAN, "-1000"),
        (date(2026, 4, 6), IBAN, "-250"),
        (date(2026, 4, 7), OTHER, "-40"),
    ]:
        t = Transaction(
            user_id=user_id, account_id=bank.id, date=d, booking_date=d, status="booked", merchant="x",
            amount=Decimal(amount), currency="CHF", counterparty_iban=iban,
        )  # fmt: skip
        db.add(t)
        rows.append(t)
    await db.flush()
    return bank, rows


async def test_link_creates_account_rule_and_marks_existing_lines(db, user_id):
    bank, rows = await _setup(db, user_id)
    result = await investments.link_account(db, user_id, name="Depot", kind="broker", iban=IBAN)
    assert result.created and result.lines_marked == 2
    acct = await db.get(Account, result.account_id)
    assert (acct.kind, acct.currency, acct.iban) == ("broker", "CHF", IBAN)
    await db.refresh(rows[0])
    await db.refresh(rows[2])
    assert rows[0].kind == "transfer" and rows[0].category_source == "rule"
    assert rows[2].kind == "regular"  # another counterparty is untouched
    rule = (
        await db.execute(select(CategorizationRule).where(CategorizationRule.user_id == user_id))
    ).scalar_one()
    assert (rule.match_field, rule.match_type, rule.pattern, rule.set_kind) == (
        "counterparty_iban", "equals", IBAN, "transfer",
    )  # fmt: skip


async def test_link_twice_changes_nothing(db, user_id):
    await _setup(db, user_id)
    first = await investments.link_account(db, user_id, name="Depot", kind="broker", iban=IBAN)
    second = await investments.link_account(db, user_id, name="Depot", kind="broker", iban=IBAN)
    assert second.account_id == first.account_id and not second.created and second.lines_marked == 0
    rules = (
        (await db.execute(select(CategorizationRule).where(CategorizationRule.user_id == user_id)))
        .scalars()
        .all()
    )
    assert len(rules) == 1


async def test_a_line_the_user_categorised_keeps_its_category_but_becomes_a_transfer(db, user_id):
    bank, rows = await _setup(db, user_id)
    other_cat = Category(user_id=user_id, name="Investments", type="expense")
    db.add(other_cat)
    await db.flush()
    rows[0].category_id, rows[0].category_source = other_cat.id, "user"
    await db.flush()
    await investments.link_account(db, user_id, name="Depot", kind="broker", iban=IBAN)
    await db.refresh(rows[0])
    assert rows[0].kind == "transfer" and rows[0].category_id == other_cat.id


async def test_marked_lines_stop_counting_as_spending_and_balances_do_not_move(db, user_id):
    bank, rows = await _setup(db, user_id)
    from app.services import accounts

    before = await accounts.compute_account_balance(db, user_id, bank)
    await investments.link_account(db, user_id, name="Depot", kind="broker", iban=IBAN)
    assert await accounts.compute_account_balance(db, user_id, bank) == before
    left = (
        (
            await db.execute(
                select(Transaction).where(Transaction.user_id == user_id, Transaction.kind == "regular")
            )
        )
        .scalars()
        .all()
    )
    assert [t.amount for t in left] == [Decimal("-40")]


async def test_bad_input_is_refused(db, user_id):
    import pytest

    from app.core.errors import Invalid

    await _setup(db, user_id)
    with pytest.raises(Invalid):
        await investments.link_account(db, user_id, name="Depot", kind="bank", iban=IBAN)
    with pytest.raises(Invalid):
        await investments.link_account(db, user_id, name="Depot", kind="broker", iban="not an iban")


async def test_paid_in_sums_the_transfer_lines(db, user_id):
    await _setup(db, user_id)
    await investments.link_account(db, user_id, name="Depot", kind="broker", iban=IBAN)
    assert await investments.paid_in(db, user_id, IBAN) == Decimal("1250")
