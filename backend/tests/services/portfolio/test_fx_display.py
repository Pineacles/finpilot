"""A foreign holding's base-currency value comes with the rate used and its day; when today's rate
cannot be fetched the last known one is used and marked, never zero."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from unittest.mock import patch

from sqlalchemy import select

from app.models.account import Account
from app.models.portfolio import Quote, StockPosition
from app.services.portfolio import holding, valuation


async def _seed(db, user_id: str) -> None:
    acct = Account(user_id=user_id, name="Depot", kind="broker", currency="USD")
    db.add(acct)
    await db.flush()
    db.add(
        StockPosition(
            user_id=user_id,
            account_id=acct.id,
            symbol="ACME",
            name="Acme",
            quantity=2,
            avg_cost_price=90,
            currency="USD",
        )
    )
    now = dt.datetime.now(dt.UTC)
    db.add(Quote(symbol="ACME", price=100, currency="USD", as_of=now, fetched_at=now))
    await db.commit()


def _market(rate):
    return (
        patch("app.services.portfolio.valuation.get_quotes_batch", return_value={}),
        patch("app.services.portfolio.valuation.get_fx_rate", return_value=rate),
        patch("app.services.portfolio.valuation.get_cached_fx_rate", return_value=None),
        patch("app.services.portfolio.valuation.get_history", return_value=[]),
    )


async def _portfolio(db, user_id, rate):
    a, b, c, d = _market(rate)
    with a, b, c, d:
        return await valuation.get_portfolio(db, user_id)


async def test_a_usd_holding_shows_its_chf_value_with_todays_rate_and_stores_it(db, user_id):
    await _seed(db, user_id)
    result = await _portfolio(db, user_id, Decimal("0.8"))
    row = result["positions"][0]
    assert row["market_value"] == Decimal("160.00")  # 2 x 100 USD x 0.8
    assert row["fx_rate"] == Decimal("0.8")
    assert row["fx_rate_date"] == dt.datetime.now(dt.UTC).date().isoformat()
    assert row["fx_rate_last_known"] is False and row["fx_unavailable"] is False
    stored = (await db.execute(select(Quote).where(Quote.symbol == "USDCHF=X"))).scalar_one()
    assert stored.price == Decimal("0.8")  # kept for the day the live lookup fails


async def test_without_todays_rate_the_last_stored_one_is_used_and_marked(db, user_id):
    await _seed(db, user_id)
    three_days_ago = dt.datetime.now(dt.UTC) - dt.timedelta(days=3)
    db.add(
        Quote(
            symbol="USDCHF=X",
            price=Decimal("0.79"),
            currency="CHF",
            as_of=three_days_ago,
            fetched_at=three_days_ago,
        )
    )
    await db.commit()
    result = await _portfolio(db, user_id, None)
    row = result["positions"][0]
    assert row["fx_unavailable"] is False
    assert row["market_value"] == Decimal("158.00")  # 2 x 100 x 0.79, not zero
    assert row["fx_rate"] == Decimal("0.79")
    assert row["fx_rate_last_known"] is True
    assert row["fx_rate_date"] == three_days_ago.date().isoformat()
    assert any("last known rate from" in w for w in result["warnings"])
    assert result["total_value"] == Decimal("158.00")


async def test_a_stored_reverse_pair_is_inverted(db, user_id):
    await _seed(db, user_id)
    when = dt.datetime.now(dt.UTC) - dt.timedelta(days=1)
    db.add(Quote(symbol="CHFUSD=X", price=Decimal("1.25"), currency="USD", as_of=when, fetched_at=when))
    await db.commit()
    row = (await _portfolio(db, user_id, None))["positions"][0]
    assert row["fx_rate"] == Decimal("0.8") and row["fx_rate_last_known"] is True


async def test_a_rate_never_known_still_says_so(db, user_id):
    await _seed(db, user_id)
    result = await _portfolio(db, user_id, None)
    row = result["positions"][0]
    assert row["fx_unavailable"] is True and row["market_value"] == 0
    assert row["fx_rate_date"] is None and row["fx_rate_last_known"] is False
    assert any("No USD→CHF exchange rate" in w for w in result["warnings"])


async def test_the_holding_card_carries_the_rate_fields(db, user_id):
    await _seed(db, user_id)
    three_days_ago = dt.datetime.now(dt.UTC) - dt.timedelta(days=3)
    db.add(
        Quote(
            symbol="USDCHF=X",
            price=Decimal("0.79"),
            currency="CHF",
            as_of=three_days_ago,
            fetched_at=three_days_ago,
        )
    )
    await db.commit()
    a, b, c, d = _market(None)
    with a, b, c, d:
        card = await holding.holding_detail(db, user_id, "ACME", "1M")
    assert card["fx_rate"] == Decimal("0.79")
    assert card["fx_rate_last_known"] is True
    assert card["fx_rate_date"] == three_days_ago.date().isoformat()
    assert card["fx_unavailable"] is False and card["value"] == Decimal("158.00")
