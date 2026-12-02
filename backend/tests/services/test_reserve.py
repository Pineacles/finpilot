"""Cash reserve: months of spending the bank cash covers, against an editable target."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.models.account import Account
from app.models.ledger import Transaction
from app.services import reserve
from tests.fixtures.users import ensure_user

D = Decimal


def test_months_of_reserve():
    assert reserve.months_of_reserve(D("9000"), D("3000")) == D("3.0")
    assert reserve.months_of_reserve(D("4500"), D("3000")) == D("1.5")
    assert reserve.months_of_reserve(D("-100"), D("3000")) == D("0.0")


def test_no_spending_means_no_figure():
    assert reserve.months_of_reserve(D("9000"), D("0")) is None


@pytest.mark.parametrize(
    ("months", "state"),
    [
        ("0.5", "low"),
        ("1.4", "low"),
        ("1.5", "building"),
        ("2.9", "building"),
        ("3.0", "reached"),
        ("7", "reached"),
    ],
)
def test_state_against_a_target_of_three(months, state):
    assert reserve.state(D(months), D("3")) == state


def test_state_without_a_figure_is_unknown():
    assert reserve.state(None, D("3")) == "unknown"


@pytest.mark.parametrize("bad", ["0", "-1", "121", "abc", "nan"])
def test_target_must_be_positive_and_sane(bad):
    with pytest.raises(ValueError):
        reserve.parse_target(bad)


def test_target_default_is_three_and_accepts_one_decimal():
    assert reserve.parse_target("") == D("3")
    assert reserve.parse_target("4.5") == D("4.5")


async def test_overview_uses_bank_cash_and_stored_target(db, user_id, monkeypatch):
    await ensure_user(db, user_id)
    bank = Account(user_id=user_id, name="Bank", kind="bank", currency="CHF", opening_balance=D(9000),
                   opening_balance_date=date(2026, 1, 1))  # fmt: skip
    db.add(bank)
    await db.flush()
    for m in (7, 8):
        d = date(2026, m, 10)
        db.add(Transaction(user_id=user_id, account_id=bank.id, date=d, booking_date=d, status="booked",
                           merchant="x", amount=D("-3000"), currency="CHF"))  # fmt: skip
    await db.flush()

    async def today(db, uid):
        return date(2026, 12, 2)

    monkeypatch.setattr("app.services.baseline.user_today", today)
    out = await reserve.overview(db, user_id)
    assert out["target_months"] == 3 and out["cash"] == 3000 and out["spending"] == 3000
    assert out["months"] == D("1.0") and out["state"] == "low"
    await reserve.set_target(db, user_id, D("1"))
    out = await reserve.overview(db, user_id)
    assert out["target_months"] == 1 and out["state"] == "reached"
