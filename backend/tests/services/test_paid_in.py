"""A pension-like account is worth what was paid into it, until a real value is entered."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from app.core.errors import Invalid
from app.models.account import Account
from app.models.ledger import Transaction
from app.services import investments, overview, paid_in, stats_trend
from app.services.user_time import user_today
from tests.fixtures.users import ensure_user

IBAN = "CH9300762011623852957"  # made-up


async def _setup(db, user_id: str, monkeypatch):
    user = await ensure_user(db, user_id)
    bank = Account(user_id=user_id, name="Bank", kind="bank", currency="CHF", opening_balance=Decimal(2000),
                   opening_balance_date=date(2026, 1, 1))  # fmt: skip
    db.add(bank)
    await db.flush()
    for d, amount in [(date(2026, 9, 1), "-10"), (date(2026, 9, 9), "-150"), (date(2026, 10, 2), "-500")]:
        db.add(Transaction(user_id=user_id, account_id=bank.id, date=d, booking_date=d, status="booked",
                           merchant="Pension", amount=Decimal(amount), currency="CHF", counterparty_iban=IBAN if amount != "-10" else None))  # fmt: skip
    await db.flush()
    link = await investments.link_account(db, user_id, name="Pension", kind="broker", iban=IBAN)
    return user, link


async def test_value_rises_on_each_payment_day_and_net_worth_does_not_jump(db, user_id, monkeypatch):
    user, link = await _setup(db, user_id, monkeypatch)
    track = (await paid_in.tracks(db, user_id))[link.account_id]
    assert track.value_on(date(2026, 9, 8)) == 0
    assert track.value_on(date(2026, 9, 9)) == 150
    assert track.value_on(date(2026, 12, 1)) == 650 and track.basis(date(2026, 12, 1)) == "paid_in"

    today = await user_today(db, user_id)
    # A window that always reaches back to the payment days, whatever today is.
    series = await stats_trend.net_worth_series(db, user_id, max(90, (today - date(2026, 9, 1)).days + 1))
    by_date = {p["date"]: p for p in series["points"]}
    before, after = by_date["2026-09-08"], by_date["2026-09-09"]
    assert after["held"] == 150 and after["bank"] == before["bank"] - 150
    assert after["net_worth"] == before["net_worth"]  # a payment moves money, it is not a loss
    assert series["points"][-1]["date"] == today.isoformat()
    assert series["points"][-1]["net_worth"] == Decimal(1990)

    result = await overview.build_overview(db, user)
    row = next(a for a in result.accounts if a.name == "Pension")
    assert (row.balance, row.basis) == (Decimal(650), "paid_in")
    assert result.net_worth == Decimal(1990)


async def test_an_entered_value_replaces_paid_in_from_its_date_and_later_payments_add(
    db, user_id, monkeypatch
):
    _, link = await _setup(db, user_id, monkeypatch)
    await paid_in.record_value(db, user_id, link.account_id, Decimal("700"), date(2026, 10, 10))
    track = (await paid_in.tracks(db, user_id))[link.account_id]
    assert track.value_on(date(2026, 10, 9)) == 650  # before the entry: still paid in
    assert track.value_on(date(2026, 10, 10)) == 700
    assert track.basis(date(2026, 10, 10)) == "entered"
    assert track.performance(date(2026, 10, 10)) == 50  # value minus paid in


async def test_only_a_paid_in_account_takes_a_value(db, user_id, monkeypatch):
    await _setup(db, user_id, monkeypatch)
    bank = (await db.execute(Account.__table__.select().where(Account.name == "Bank"))).first()
    with pytest.raises(Invalid):
        await paid_in.record_value(db, user_id, bank.id, Decimal(1), date(2026, 10, 10))


async def test_figures_show_paid_in_until_a_value_exists_then_gain_and_return(db, user_id, monkeypatch):
    _, link = await _setup(db, user_id, monkeypatch)
    track = (await paid_in.tracks(db, user_id))[link.account_id]
    day = date(2026, 12, 1)
    before = paid_in.figures(track, day)
    assert before["basis"] == "paid_in" and before["paid_in"] == 650
    assert before["gain"] is None and before["return_pct"] is None

    await paid_in.record_value(db, user_id, link.account_id, Decimal("715"), date(2026, 11, 1))
    track = (await paid_in.tracks(db, user_id))[link.account_id]
    after = paid_in.figures(track, day)
    assert after["basis"] == "entered"
    assert (after["value"], after["paid_in"], after["gain"]) == (715, 650, 65)
    assert after["return_pct"] == Decimal("10.00")
