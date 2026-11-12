"""The numbers of a mixed CHF/USD portfolio, pinned end to end: valuation, snapshot, history and timeline.

Rate rules: the spot USD to CHF rate (0.80 here) converts every USD value of one request; the cost basis
is what the buys cost in CHF on their days (the recorded cash effect), so the profit of a foreign holding
contains the exchange effect and matches the value history. The history ends on the same total the
portfolio page shows (holdings plus cash).
"""

from __future__ import annotations

import datetime as dt
from contextlib import contextmanager
from decimal import Decimal
from unittest.mock import patch

from app.models.portfolio import Quote, StockTransaction, SymbolClassification
from app.services.portfolio import ledger, snapshots, timeline, valuation
from app.services.user_time import user_today
from tests.ingest.helpers import make_account

D = Decimal
RATE = D("0.80")


def at(day: dt.date) -> dt.datetime:
    return dt.datetime.combine(day, dt.time(10), tzinfo=dt.UTC)


async def _trade(db, uid, acct, symbol, kind, qty, price, day, ccy, *, fees="0", cash=None):
    db.add(
        StockTransaction(
            user_id=uid, account_id=acct.id, symbol=symbol, type=kind, quantity=D(qty), price=D(price),
            fees=D(fees), currency=ccy, executed_at=at(day), cash_amount=D(cash) if cash is not None else None,
        )
    )  # fmt: skip


async def _world(db, uid, *, funded: bool):
    """VWRL.SW (CHF): 10 @ 100, now 110. AAPL (USD): 10 @ 50 + 5 USD fee booked at 0.90, now 60."""
    today = await user_today(db, uid)
    acct = await make_account(db, uid, name="Depot", kind="broker", iban=None)
    start = today - dt.timedelta(days=10)
    if funded:
        await _trade(db, uid, acct, "CASH", "deposit", "10000", "1", start, "CHF", cash="10000")
    await _trade(db, uid, acct, "VWRL.SW", "buy", "10", "100", start, "CHF", cash="-1000" if funded else None)
    await _trade(
        db, uid, acct, "AAPL", "buy", "10", "50", start, "USD", fees="5", cash="-454.50" if funded else None
    )
    await db.flush()
    await ledger.recompute_positions(db, uid, acct.id, ["VWRL.SW", "AAPL"])
    await ledger.recompute_cash(db, uid, acct.id)
    now = dt.datetime.now(dt.UTC)
    db.add(Quote(symbol="VWRL.SW", price=110, currency="CHF", as_of=now, fetched_at=now))
    db.add(Quote(symbol="AAPL", price=60, currency="USD", as_of=now, fetched_at=now))
    for sym in ("VWRL.SW", "AAPL"):
        db.add(SymbolClassification(user_id=uid, symbol=sym, asset_type="private", source="user"))
    await db.commit()
    return today, start


@contextmanager
def market(today: dt.date, start: dt.date):
    """No live prices (the stored quotes stand), a fixed USD rate and flat closes for the history."""

    days = [(start + dt.timedelta(days=n)).isoformat() for n in (0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10)]

    async def history(symbol, range="1y", interval="1d"):
        close = D(110) if symbol == "VWRL.SW" else D(60)
        return [{"date": day, "close": close} for day in days]

    async def fx_history(from_ccy, to_ccy, range="1y"):
        return {day: RATE for day in days}

    with (
        patch("app.services.portfolio.valuation.get_quotes_batch", return_value={}),
        patch("app.services.portfolio.valuation.get_fx_rate", return_value=RATE),
        patch("app.services.portfolio.valuation.get_history", return_value=[]),
        patch("app.services.portfolio.timeline.get_history", side_effect=history),
        patch("app.services.portfolio.timeline.get_fx_history", side_effect=fx_history),
        patch("app.services.portfolio.timeline.get_fx_rate", return_value=RATE),
        patch("app.services.portfolio.cost_basis.get_fx_history", side_effect=fx_history),
    ):
        yield


async def test_every_chf_figure_is_converted_with_the_same_rate(db, user_id):
    today, start = await _world(db, user_id, funded=True)
    with market(today, start):
        pf = await valuation.get_portfolio(db, user_id)

    by = {p["symbol"]: p for p in pf["positions"]}
    chf, usd = by["VWRL.SW"], by["AAPL"]
    # CHF holding: nothing to convert
    assert (chf["market_value"], chf["unrealized_pnl"], chf["fx_rate"]) == (D(1100), D(100), None)
    # USD holding: price stays USD, the value is 10 x 60 USD x 0.80 = 480 CHF, the cost the 454.50 CHF
    # the buy took out of cash (booked at 0.90): profit 25.50 = price effect + currency effect
    assert (usd["last_price"], usd["avg_cost_price"], usd["currency"]) == (D(60), D(50), "USD")
    assert (usd["market_value"], usd["cost_basis"], usd["unrealized_pnl"], usd["fx_rate"]) == (
        D(480), D("454.50"), D("25.50"), RATE,
    )  # fmt: skip
    assert usd["price_effect"] == D("90.90") and usd["currency_effect"] == D("-65.40")
    assert chf["price_effect"] is None and chf["currency_effect"] is None
    assert pf["fx_rates"] == {"USD": RATE}
    # totals add the CHF figures only
    assert (pf["total_value"], pf["total_cost"], pf["total_pnl"]) == (D(1580), D("1454.50"), D("125.50"))
    assert pf["total_pnl_pct"].quantize(D("0.01")) == D("8.63")
    assert pf["invested"] == D(10000)  # deposits only: every buy moved cash
    assert pf["cash_balance"] == D("8545.50") and pf["net_deposits"] == D(10000)
    assert [p["weight_pct"].quantize(D("0.1")) for p in pf["positions"]] == [D("69.6"), D("30.4")]
    assert pf["base_currency"] == "CHF" and pf["warnings"] == []


async def test_snapshot_timeline_and_page_end_on_one_total(db, user_id):
    today, start = await _world(db, user_id, funded=True)
    with market(today, start):
        pf = await valuation.get_portfolio(db, user_id)
        snap = await snapshots.write_snapshot(db, user_id)
        points = await timeline.build_value_timeline(db, user_id)
    page_total = pf["total_value"] + pf["cash_balance"]  # 1580 + 8545.50
    assert page_total == D("10125.50")
    assert snap is not None and snap.total_value == page_total and snap.total_cost == D("1454.50")
    first, last = points[0], points[-1]
    assert last["date"] == today.isoformat() and last["value"] == page_total
    # the money put in is the 10000 deposit; the line starts at 10000 minus the fee drag and ends on the gain
    assert first["cost"] == last["cost"] == D(10000)
    assert last["pnl"] == D("125.50") and first["value"] == D("10125.50")
    assert pf["total_pnl"] == last["pnl"]  # holdings profit and the history's profit agree
    assert all(p["value"] > 9000 for p in points)  # never a negative-cash dip


async def test_buys_without_a_cash_effect_do_not_turn_the_history_into_a_loss(db, user_id):
    """The demo case: no deposit, trades booked without touching cash. Value is the holdings (the page
    total), the cost is what the trades cost in CHF, and the pnl is the gain, not the purchase price."""
    today, start = await _world(db, user_id, funded=False)
    with market(today, start):
        pf = await valuation.get_portfolio(db, user_id)
        points = await timeline.build_value_timeline(db, user_id)
    assert pf["cash_balance"] == 0 and pf["net_deposits"] == 0
    last = points[-1]
    assert last["value"] == pf["total_value"] == D(1580)
    assert pf["invested"] == D("1404.00")  # outside funding at the buy day's rate: same as the timeline
    assert last["cost"] == D("1404.00")  # 1000 CHF + (10 x 50 + 5 fee) USD x 0.80 on that day
    assert last["pnl"] == D("176.00")
    assert points[0]["value"] > 1000  # not -9000


async def test_a_currency_without_a_rate_is_left_out_with_a_warning_never_one_to_one(db, user_id):
    today, start = await _world(db, user_id, funded=True)
    with (
        market(today, start),
        patch("app.services.portfolio.valuation.get_fx_rate", return_value=None),
        patch("app.services.portfolio.valuation.get_cached_fx_rate", return_value=None),
    ):
        pf = await valuation.get_portfolio(db, user_id)
    usd = next(p for p in pf["positions"] if p["symbol"] == "AAPL")
    assert usd["fx_unavailable"] is True and usd["market_value"] == 0
    assert pf["total_value"] == D(1100) and pf["total_cost"] == D(1000)
    assert any("USD" in w and "excluded" in w for w in pf["warnings"])
