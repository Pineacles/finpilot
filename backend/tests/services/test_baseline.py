"""The owner's usual month: average salary and spending over six complete months, cash on banks."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from app.models.account import Account
from app.models.categorization import Category
from app.models.ledger import Transaction
from app.services import baseline
from tests.fixtures.users import ensure_user


def test_window_is_the_six_complete_months_before_today():
    assert baseline.window(date(2026, 12, 2)) == (date(2026, 6, 1), date(2026, 11, 30))
    assert baseline.window(date(2026, 3, 15)) == (date(2025, 9, 1), date(2026, 2, 28))


async def _world(db, user_id):
    await ensure_user(db, user_id)
    bank = Account(user_id=user_id, name="Bank", kind="bank", currency="CHF", opening_balance=Decimal(1000),
                   opening_balance_date=date(2026, 1, 1))  # fmt: skip
    card = Account(user_id=user_id, name="Card", kind="card", currency="CHF")
    income = Category(user_id=user_id, name="Income", type="income")
    db.add_all([bank, card, income])
    await db.flush()
    salary = Category(user_id=user_id, name="Salary", type="income", parent_id=income.id)
    db.add(salary)
    await db.flush()

    def tx(d, amount, **kw):
        db.add(Transaction(user_id=user_id, account_id=kw.pop("acct", bank.id), date=d, booking_date=d,
                           status="booked", merchant="x", amount=Decimal(amount), currency="CHF", **kw))  # fmt: skip

    for m in (7, 8):  # two months with data
        tx(date(2026, m, 25), "8000", category_id=salary.id)
        tx(date(2026, m, 10), "-3000")
    tx(date(2026, 8, 12), "-2000", kind="transfer")  # a transfer is not spending
    tx(date(2026, 8, 13), "-900", kind="settlement")  # neither is a card bill
    tx(date(2026, 8, 14), "-700", kind="adjustment", acct=card.id)  # nor a placeholder
    tx(date(2026, 8, 15), "500")  # money in that is not salary
    await db.flush()
    return bank


async def test_averages_cover_months_with_data_and_leave_out_non_spending(db, user_id, monkeypatch):
    await _world(db, user_id)
    monkeypatch.setattr("app.services.baseline.user_today", _today(date(2026, 12, 2)))
    b = await baseline.compute(db, user_id)
    assert b.months == 2
    assert b.net_salary == Decimal("8000.00")
    assert b.spending == Decimal("3000.00")


async def test_cash_is_the_bank_balance_only(db, user_id):
    await _world(db, user_id)
    assert await baseline.bank_cash(db, user_id) == Decimal("1000") + 16000 - 6000 - 2000 - 900 + 500


async def test_another_users_rows_are_not_counted(db, user_id, user, monkeypatch):
    await _world(db, user_id)
    other = await user()
    monkeypatch.setattr("app.services.baseline.user_today", _today(date(2026, 12, 2)))
    b = await baseline.compute(db, other.id)
    assert (b.net_salary, b.spending, b.cash) == (0, 0, 0)


def _today(d):
    async def fake(db, user_id):
        return d

    return fake
