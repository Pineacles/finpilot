"""Cost basis in CHF from the buys (average cost): P/L, price and currency effect, headline figure."""

from __future__ import annotations

import datetime as dt
from contextlib import contextmanager
from decimal import Decimal
from unittest.mock import patch

from sqlalchemy import select

from app.models.portfolio import Quote, StockPosition, StockTransaction, SymbolClassification
from app.services.portfolio import ledger, valuation
from tests.ingest.helpers import make_account

D = Decimal
NOW_RATE = D("0.80")
BUY_DAY = dt.date(2026, 6, 1)


def at(day: dt.date) -> dt.datetime:
    return dt.datetime.combine(day, dt.time(10), tzinfo=dt.UTC)


async def _trade(db, uid, acct, kind, qty, price, day, *, cash=None, fees="0", ccy="USD", symbol="USDCO"):
    db.add(
        StockTransaction(
            user_id=uid, account_id=acct.id, symbol=symbol, type=kind, quantity=D(qty), price=D(price),
            fees=D(fees), currency=ccy, executed_at=at(day), cash_amount=D(cash) if cash is not None else None,
        )
    )  # fmt: skip


async def _world(db, uid, trades, price="100"):
    acct = await make_account(db, uid, name="Depot", kind="broker", iban=None)
    for t in trades:
        await _trade(db, uid, acct, **t)
    await db.flush()
    await ledger.recompute_positions(db, uid, acct.id, ["USDCO"])
    await ledger.recompute_cash(db, uid, acct.id)
    now = dt.datetime.now(dt.UTC)
    db.add(Quote(symbol="USDCO", price=D(price), currency="USD", as_of=now, fetched_at=now))
    db.add(SymbolClassification(user_id=uid, symbol="USDCO", asset_type="private", source="user"))
    await db.commit()
    return acct


@contextmanager
def market(history=None):
    async def fx_history(from_ccy, to_ccy, range="1y"):
        return history or {}

    with (
        patch("app.services.portfolio.valuation.get_quotes_batch", return_value={}),
        patch("app.services.portfolio.valuation.get_fx_rate", return_value=NOW_RATE),
        patch("app.services.portfolio.valuation.get_history", return_value=[]),
        patch("app.services.portfolio.cost_basis.get_fx_history", side_effect=fx_history),
    ):
        yield


def _pos(pf):
    return next(p for p in pf["positions"] if p["symbol"] == "USDCO")


async def test_usd_buy_at_one_then_rate_falls_is_a_currency_loss(db, user_id):
    """Bought USD 1000 at 1.00 (1000 CHF left cash), rate now 0.80, price unchanged: -200 CHF, all currency."""
    await _world(db, user_id, [dict(kind="buy", qty="10", price="100", day=BUY_DAY, cash="-1000")])
    with market():
        pf = _pos(await valuation.get_portfolio(db, user_id))
    assert (pf["market_value"], pf["cost_basis"], pf["unrealized_pnl"]) == (D(800), D(1000), D(-200))
    assert pf["price_effect"] == 0 and pf["currency_effect"] == D(-200)
    assert pf["pnl_pct"] == D(-20)


async def test_price_and_currency_effects_add_up(db, user_id):
    """Price rose 10 percent, the rate fell 20 percent: the two effects are reported apart."""
    await _world(
        db, user_id, [dict(kind="buy", qty="10", price="100", day=BUY_DAY, cash="-1000")], price="110"
    )
    with market():
        row = _pos(await valuation.get_portfolio(db, user_id))
    assert row["unrealized_pnl"] == D(-120)  # 10 x 110 x 0.80 = 880 against 1000
    assert row["price_effect"] == D(100)  # 10 USD x 10 units at the rate of the purchase (1.00)
    assert row["currency_effect"] == D(-220)  # 1100 USD x (0.80 - 1.00)
    assert row["price_effect"] + row["currency_effect"] == row["unrealized_pnl"]


async def test_buy_without_cash_effect_uses_the_buy_day_rate(db, user_id):
    await _world(db, user_id, [dict(kind="buy", qty="10", price="100", day=BUY_DAY, fees="10")])
    with market(history={"2026-05-29": D("0.95"), "2026-06-01": D("0.90")}):
        pf = await valuation.get_portfolio(db, user_id)
    row = _pos(pf)
    assert row["cost_basis"] == D("909.00")  # (1000 + 10 fee) USD x 0.90 on the buy day
    assert row["unrealized_pnl"] == D("800") - D("909.00")
    assert pf["invested"] == D("909.00") and pf["net_deposits"] == 0  # outside money, not profit


async def test_missing_history_falls_back_to_the_current_rate(db, user_id):
    await _world(db, user_id, [dict(kind="buy", qty="10", price="100", day=BUY_DAY)])
    with market(history={}):
        row = _pos(await valuation.get_portfolio(db, user_id))
    assert row["cost_basis"] == D(800) and row["unrealized_pnl"] == 0


async def test_a_sell_takes_out_the_average_cost(db, user_id):
    """Buys at 0.90 and 1.00: 20 units cost 1900 CHF (average 95); selling 5 leaves 15 at 1425."""
    await _world(
        db,
        user_id,
        [
            dict(kind="buy", qty="10", price="100", day=BUY_DAY, cash="-900"),
            dict(kind="buy", qty="10", price="100", day=BUY_DAY + dt.timedelta(days=1), cash="-1000"),
            dict(kind="sell", qty="5", price="100", day=BUY_DAY + dt.timedelta(days=2), cash="400"),
        ],
    )
    with market():
        row = _pos(await valuation.get_portfolio(db, user_id))
    assert row["quantity"] == 15 and row["cost_basis"] == D(1425)
    assert row["market_value"] == D(1200) and row["unrealized_pnl"] == D(-225)


async def test_hand_edited_position_keeps_the_average_cost_fallback(db, user_id):
    await _world(db, user_id, [dict(kind="buy", qty="10", price="100", day=BUY_DAY, cash="-1000")])
    pos = (await db.execute(select(StockPosition).where(StockPosition.symbol == "USDCO"))).scalar_one()
    pos.quantity = D(12)  # no longer what the log replays to
    await db.commit()
    with market():
        row = _pos(await valuation.get_portfolio(db, user_id))
    assert row["cost_basis"] == D(960)  # 12 x 100 USD x 0.80, the old rule


async def test_holding_card_shows_price_and_currency_effect(db, user_id):
    from app.services.portfolio import holding

    await _world(db, user_id, [dict(kind="buy", qty="10", price="100", day=BUY_DAY, cash="-1000")])
    with (
        market(),
        patch("app.services.portfolio.holding.get_history", return_value=[]),
        patch("app.services.market.daily_closes.get_history", return_value=[]),
    ):
        card = await holding.holding_detail(db, user_id, "USDCO", "1M")
    assert (card["pnl"], card["cost_basis"]) == (D(-200), D(1000))
    assert (card["price_effect"], card["currency_effect"]) == (0, D(-200))
