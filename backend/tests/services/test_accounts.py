"""accounts: balances per plan A.2 (booked, available, card owed) and settlement pattern CRUD."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.models.account import Account
from app.models.ledger import Transaction
from app.services import accounts
from app.services.accounts import AccountNotFoundError
from tests.fixtures.users import ensure_user


async def _make_account(db, user_id: str, kind_: str = "bank", name: str = "Bank", **kwargs) -> Account:
    await ensure_user(db, user_id)
    acct = Account(user_id=user_id, name=name, kind=kind_, currency="CHF", **kwargs)
    db.add(acct)
    await db.flush()
    return acct


async def _add_txn(db, user_id: str, account_id: str, d: date, amount: Decimal, merchant: str = "X"):
    t = Transaction(
        user_id=user_id, account_id=account_id, date=d, merchant=merchant, amount=amount, currency="CHF"
    )
    db.add(t)
    await db.flush()
    return t


async def test_balance_without_opening_is_sum_of_rows(db, user_id):
    acct = await _make_account(db, user_id)
    await _add_txn(db, user_id, acct.id, date(2026, 1, 1), -50)
    await _add_txn(db, user_id, acct.id, date(2026, 1, 2), 100)
    await db.commit()

    balance = await accounts.compute_account_balance(db, user_id, acct)
    assert balance == 50


async def test_booked_and_available_balance_and_card_owed(db, user_id):
    """A.2: booked = opening + booked rows; available adds pending; void counts nowhere."""
    acct = await _make_account(
        db,
        user_id,
        kind_="card",
        name="Card",
        opening_balance=Decimal("-100"),
        opening_balance_date=date(2026, 1, 1),
    )
    await _add_txn(db, user_id, acct.id, date(2026, 1, 2), Decimal("-30"))
    pending = await _add_txn(db, user_id, acct.id, date(2026, 1, 3), Decimal("-20"))
    pending.status = "pending"
    pending.booking_date = None
    voided = await _add_txn(db, user_id, acct.id, date(2026, 1, 4), Decimal("-999"))
    voided.status = "void"
    voided.booking_date = None
    await db.commit()

    assert await accounts.booked_balance(db, user_id, acct) == Decimal("-130")
    assert await accounts.available_balance(db, user_id, acct) == Decimal("-150")
    listed = (await accounts.list_accounts_with_balances(db, user_id))[0]
    assert listed["booked_balance"] == Decimal("-130")
    assert listed["available_balance"] == Decimal("-150")
    assert listed["owed"] == Decimal("150")


async def test_opening_balance_is_added_to_every_booked_row(db, user_id):
    acct = await _make_account(
        db, user_id, opening_balance=Decimal("1000"), opening_balance_date=date(2026, 1, 1)
    )
    await _add_txn(db, user_id, acct.id, date(2026, 1, 2), -100)
    await _add_txn(db, user_id, acct.id, date(2026, 1, 3), 20)
    await db.commit()

    assert await accounts.compute_account_balance(db, user_id, acct) == 1000 - 100 + 20


async def test_set_balance_moves_only_the_opening_balance(db, user_id):
    acct = await _make_account(db, user_id)
    await _add_txn(db, user_id, acct.id, date(2026, 1, 2), -100)
    await db.commit()

    previous, updated = await accounts.set_account_balance(db, user_id, acct.id, Decimal("500.00"))
    assert previous == Decimal("-100")
    assert updated.opening_balance == Decimal("600.00")
    assert await accounts.booked_balance(db, user_id, updated) == Decimal("500.00")
    assert updated.opening_balance_date == date(2026, 1, 1)


async def test_get_credit_card_accounts_scoped(db, user_id):
    cc = await _make_account(db, user_id, kind_="card", name="Cumulus")
    await _make_account(db, user_id, kind_="bank", name="Valiant")
    await _make_account(db, "00000000-0000-4000-8000-000000000002", kind_="card", name="Other Cumulus")
    await db.commit()

    cards = await accounts.get_credit_card_accounts(db, user_id)
    assert [c.id for c in cards] == [cc.id]


async def test_update_settlement_patterns(db, user_id):
    cc = await _make_account(db, user_id, kind_="card", name="Cumulus")
    await db.commit()

    updated = await accounts.update_settlement_patterns(db, user_id, cc.id, ["Cembra AG", " Cumulus Card "])
    assert updated.settlement_patterns == ["cembra ag", "cumulus card"]

    # Clearing goes back to None (defaults apply)
    cleared = await accounts.update_settlement_patterns(db, user_id, cc.id, None)
    assert cleared.settlement_patterns is None


async def test_update_settlement_patterns_rejects_non_credit_card(db, user_id):
    bank = await _make_account(db, user_id, kind_="bank", name="Valiant")
    await db.commit()
    with pytest.raises(ValueError):
        await accounts.update_settlement_patterns(db, user_id, bank.id, ["cembra"])


async def test_update_settlement_patterns_scoped_to_owner(db, user_id):
    cc = await _make_account(db, "00000000-0000-4000-8000-000000000002", kind_="card", name="Cumulus")
    await db.commit()
    with pytest.raises(AccountNotFoundError):
        await accounts.update_settlement_patterns(db, user_id, cc.id, ["cembra"])
