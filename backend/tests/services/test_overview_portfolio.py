"""The dashboard's net worth values the portfolio in the base currency, cash included."""

from __future__ import annotations

from decimal import Decimal

from app.models.account import Account
from app.models.portfolio import StockPosition
from app.models.user import User
from app.services import overview
from app.services.portfolio import valuation
from tests.fixtures.users import ensure_user


async def test_foreign_holdings_are_converted_and_broker_cash_is_added(db, user_id, monkeypatch):
    user = await ensure_user(db, user_id)
    assert isinstance(user, User)
    acct = Account(user_id=user_id, name="Depot", kind="broker", currency="CHF")
    db.add(acct)
    await db.flush()
    db.add_all(
        [
            StockPosition(user_id=user_id, account_id=acct.id, symbol="ACME", name="Acme", quantity=Decimal(10),
                          avg_cost_price=Decimal(90), currency="USD"),
            StockPosition(user_id=user_id, account_id=acct.id, symbol="CASH", name="Cash", quantity=Decimal("100.50"),
                          avg_cost_price=Decimal(1), currency="CHF"),
        ]
    )  # fmt: skip
    await db.flush()

    async def prices(_db, positions, _classes):
        return {"ACME": {"price": Decimal(100), "currency": "USD"}}, set(), []

    async def rates(_db, _positions, _base):
        return {"USD": Decimal("0.8")}, set(), [], {}

    monkeypatch.setattr(valuation, "_price_stock_positions", prices)
    monkeypatch.setattr(valuation, "_fx_rates_for_positions", rates)
    result = await overview.build_overview(db, user)
    assert result.portfolio_value == Decimal("900.50")  # 10 x 100 USD x 0.8 + 100.50 cash
    assert result.net_worth == Decimal("900.50")


async def test_a_listing_quoted_in_another_currency_than_the_broker_named_is_not_converted_twice(
    db, user_id, monkeypatch
):
    user = await ensure_user(db, user_id)
    depot = Account(user_id=user_id, name="Depot", kind="broker", currency="CHF")
    pension = Account(user_id=user_id, name="Pension", kind="broker", currency="CHF")
    bank = Account(user_id=user_id, name="Bank", kind="bank", currency="CHF")
    db.add_all([depot, pension, bank])
    await db.flush()
    db.add_all(
        [
            StockPosition(user_id=user_id, account_id=depot.id, symbol="FUND", name="Fund", quantity=Decimal(10),
                          avg_cost_price=Decimal(125), currency="USD"),
            StockPosition(user_id=user_id, account_id=depot.id, symbol="CASH", name="Cash", quantity=Decimal(50),
                          avg_cost_price=Decimal(1), currency="CHF"),
        ]
    )  # fmt: skip
    await db.flush()

    async def prices(_db, positions, _classes):
        return {"FUND": {"price": Decimal(100), "currency": "CHF"}}, set(), []  # the feed quotes CHF

    async def rates(_db, positions, _base):
        assert {p.currency for p in positions} >= {"USD", "CHF"}
        return {"USD": Decimal("0.8")}, set(), [], {}

    monkeypatch.setattr(valuation, "_price_stock_positions", prices)
    monkeypatch.setattr(valuation, "_fx_rates_for_positions", rates)
    result = await overview.build_overview(db, user)
    assert result.portfolio_value == Decimal(1050)  # 10 x 100 CHF + 50 cash, no USD rate on a CHF price
    by_name = {a.name: a.balance for a in result.accounts}
    assert by_name["Depot"] == Decimal(1050)
    assert by_name["Pension"] is None  # no positions: no value yet, not zero
    assert result.net_worth == Decimal(1050)
