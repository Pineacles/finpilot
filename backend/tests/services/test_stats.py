"""stats: what counts as income and spending.

Only `regular` rows that are not `void` count, and rows in a category of type `transfer` are left
out. Pending rows count on their event date. The category NAME never decides anything.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from app.models.account import Account
from app.models.categorization import Category
from app.models.ledger import Transaction
from app.services import stats as stats_service


async def _make_account(db, user_id: str) -> Account:
    acct = Account(user_id=user_id, name="Bank", kind="bank", currency="CHF")
    db.add(acct)
    await db.flush()
    return acct


async def _make_category(db, user_id: str, name: str, type_: str = "expense") -> Category:
    cat = Category(user_id=user_id, name=name, type=type_)
    db.add(cat)
    await db.flush()
    return cat


async def test_transfer_category_excluded_from_monthly_income_expense(db, user_id):
    acct = await _make_account(db, user_id)
    transfer_cat = await _make_category(db, user_id, "Transfer", "transfer")
    groceries_cat = await _make_category(db, user_id, "Groceries")
    await db.commit()

    db.add_all(
        [
            # A large outgoing "Viseca" settlement payment, categorized Transfer,
            # must NOT count as an expense.
            Transaction(
                user_id=user_id,
                account_id=acct.id,
                date=date(2026, 1, 10),
                merchant="Viseca Bill Payment",
                amount=Decimal("-500.0"),
                currency="CHF",
                category_id=transfer_cat.id,
            ),
            # A real expense: must count.
            Transaction(
                user_id=user_id,
                account_id=acct.id,
                date=date(2026, 1, 12),
                merchant="Migros",
                amount=Decimal("-50.0"),
                currency="CHF",
                category_id=groceries_cat.id,
            ),
        ]
    )
    await db.commit()

    result = await stats_service.monthly_stats(db, user_id, year=2026, month=1)

    assert result["summary"]["expenses"] == 50.0
    assert result["summary"]["txn_count"] == 1
    # The Transfer-categorized row must not show up in the per-category breakdown either.
    assert [c["name"] for c in result["categories"]] == ["Groceries"]


async def test_transfer_category_excluded_from_yearly_income_expense(db, user_id):
    acct = await _make_account(db, user_id)
    transfer_cat = await _make_category(db, user_id, "Transfer", "transfer")
    await db.commit()

    db.add_all(
        [
            Transaction(
                user_id=user_id,
                account_id=acct.id,
                date=date(2026, 3, 1),
                merchant="Viseca Bill Payment",
                amount=Decimal("-500.0"),
                currency="CHF",
                category_id=transfer_cat.id,
            ),
            Transaction(
                user_id=user_id,
                account_id=acct.id,
                date=date(2026, 3, 2),
                merchant="Employer",
                amount=Decimal("6000.0"),
                currency="CHF",
            ),
        ]
    )
    await db.commit()

    result = await stats_service.yearly_stats(db, user_id, year=2026)

    assert result["summary"]["income"] == 6000.0
    assert result["summary"]["expenses"] == 0.0


async def test_category_name_does_not_exclude_but_category_type_does(db, user_id):
    """Exclusion follows the category TYPE (`transfer`) and the row KIND, never a name: a category
    that is merely called "Transfer" but has type expense counts as spending."""
    acct = await _make_account(db, user_id)
    named_transfer = await _make_category(db, user_id, "Transfer", "expense")
    await db.commit()
    db.add(
        Transaction(
            user_id=user_id,
            account_id=acct.id,
            date=date(2026, 1, 10),
            merchant="Shop",
            amount=Decimal("-40.00"),
            currency="CHF",
            category_id=named_transfer.id,
        )
    )
    await db.commit()
    result = await stats_service.monthly_stats(db, user_id, year=2026, month=1)
    assert result["summary"]["expenses"] == 40.0


async def _row(db, user_id, account_id, amount: str, **fields):
    row = Transaction(
        user_id=user_id,
        account_id=account_id,
        date=fields.pop("date", date(2026, 2, 10)),
        merchant=fields.pop("merchant", "Row"),
        amount=Decimal(amount),
        currency="CHF",
        **fields,
    )
    db.add(row)
    await db.flush()
    return row


async def test_transfer_settlement_and_void_rows_never_count_as_spending(db, user_id):
    acct = await _make_account(db, user_id)
    await _row(db, user_id, acct.id, "-25.00", merchant="Real purchase")
    await _row(db, user_id, acct.id, "-300.00", merchant="To savings", kind="transfer")
    await _row(db, user_id, acct.id, "-900.00", merchant="Card bill", kind="settlement")
    await _row(db, user_id, acct.id, "-77.00", merchant="Adjustment", kind="adjustment")
    await _row(
        db, user_id, acct.id, "-60.00", merchant="Expired", status="void", void_reason="not_in_statement"
    )
    await _row(db, user_id, acct.id, "400.00", merchant="Own transfer in", kind="transfer")
    await db.commit()

    monthly = await stats_service.monthly_stats(db, user_id, year=2026, month=2)
    assert monthly["summary"]["expenses"] == Decimal("25.00")
    assert monthly["summary"]["income"] == 0
    assert monthly["summary"]["txn_count"] == 1
    assert [m["merchant"] for m in monthly["top_merchants"]] == ["Real purchase"]
    assert monthly["account_breakdown"][0]["total"] == Decimal("25.00")

    yearly = await stats_service.yearly_stats(db, user_id, year=2026)
    assert yearly["summary"]["expenses"] == Decimal("25.00")
    assert yearly["summary"]["income"] == 0


async def test_pending_card_purchase_counts_on_its_event_date(db, user_id):
    """A purchase is spending the day it was made, before the bill is booked or paid."""
    card = Account(user_id=user_id, name="Card", kind="card", currency="CHF")
    db.add(card)
    await db.flush()
    await _row(db, user_id, card.id, "-42.50", merchant="Shop", status="pending", date=date(2026, 2, 3))
    await _row(
        db, user_id, card.id, "-10.00", merchant="Booked shop", status="booked", date=date(2026, 2, 20)
    )
    await db.commit()

    february = await stats_service.monthly_stats(db, user_id, year=2026, month=2)
    assert february["summary"]["expenses"] == Decimal("52.50")
    march = await stats_service.monthly_stats(db, user_id, year=2026, month=3)
    assert march["summary"]["expenses"] == 0
