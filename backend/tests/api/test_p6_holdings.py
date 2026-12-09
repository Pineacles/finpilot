"""The selected-holding card and the session routes to edit or delete a trade."""

from __future__ import annotations

import datetime as dt
from contextlib import contextmanager
from decimal import Decimal
from unittest.mock import patch

import pytest
from sqlalchemy import select

from app.core import clock
from app.models.portfolio import DailyClose, Quote, StockPosition, StockTransaction
from app.services.market import daily_closes
from app.services.portfolio import ledger
from tests.ingest.helpers import make_account


def d(value: object) -> Decimal:
    return Decimal(str(value))


def at(month: int, day: int) -> dt.datetime:
    return dt.datetime(2026, month, day, 10, tzinfo=dt.UTC)


async def _log(db, user_id, account_id, symbol, kind, qty, price, when, *, cash=None, fees="0"):
    row = StockTransaction(
        user_id=user_id,
        account_id=account_id,
        symbol=symbol,
        type=kind,
        quantity=Decimal(qty),
        price=Decimal(price),
        fees=Decimal(fees),
        currency="CHF",
        executed_at=when,
        cash_amount=Decimal(cash) if cash is not None else None,
    )
    db.add(row)
    await db.flush()
    return row


async def _world(db, user_id):
    """AAA: buy 10 @100, buy 10 @120, sell 5 @130, a 12.50 dividend; held 15 at an average of 110."""
    acct = await make_account(db, user_id, name="Depot", kind="broker", iban=None)
    rows = {
        "buy1": await _log(db, user_id, acct.id, "AAA", "buy", "10", "100", at(3, 1), cash="-1000"),
        "buy2": await _log(db, user_id, acct.id, "AAA", "buy", "10", "120", at(3, 3), cash="-1200"),
        "sell": await _log(db, user_id, acct.id, "AAA", "sell", "5", "130", at(3, 10), cash="650"),
        "div": await _log(db, user_id, acct.id, "AAA", "dividend", "0", "0", at(3, 12), cash="12.50"),
        "other": await _log(db, user_id, acct.id, "BBB", "buy", "1", "50", at(3, 2), cash="-50"),
    }
    await ledger.recompute_positions(db, user_id, acct.id, ["AAA", "BBB"])
    await ledger.recompute_cash(db, user_id, acct.id)
    now = dt.datetime.now(dt.UTC)
    db.add(Quote(symbol="AAA", price=150, currency="CHF", as_of=now, fetched_at=now))
    db.add(Quote(symbol="BBB", price=50, currency="CHF", as_of=now, fetched_at=now))
    await db.commit()
    return acct, rows


@pytest.fixture(autouse=True)
def _fresh_backfill_memory():
    daily_closes._backfilled.clear()


@contextmanager
def market(history=None, backfill=None):
    """`history` is what the live feed returns; `backfill` what the first-use backfill finds."""
    live = {
        "AAA": {"price": Decimal(150), "change": Decimal(3), "change_pct": Decimal("2.0")},
        "BBB": {"price": Decimal(50), "change": Decimal(0), "change_pct": Decimal(0)},
    }
    calls: list[tuple[str, str]] = []

    async def fake_history(symbol, range="1y", interval="1d"):
        calls.append((range, interval))
        return history or []

    async def quotes(symbols, db=None, **_):
        return {s: live[s] for s in symbols if s in live}

    with (
        patch("app.services.portfolio.valuation.get_quotes_batch", side_effect=quotes),
        patch("app.services.portfolio.valuation.get_fx_rate", return_value=1.0),
        patch("app.services.portfolio.valuation.get_history", return_value=[]),
        patch("app.services.portfolio.holding.get_history", side_effect=fake_history),
        patch("app.services.market.daily_closes.get_history", return_value=backfill or []),
    ):
        yield calls


async def test_holding_card_numbers_markers_and_series(db, auth_client):
    await _world(db, auth_client.user.id)
    history = [{"date": f"2026-03-{day:02d}", "close": Decimal(100 + day)} for day in range(1, 16)]
    with market(history) as calls:
        resp = await auth_client.get("/api/dashboard/portfolio/holdings/aaa", params={"range": "1M"})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert calls == [("1mo", "1d")]

    assert body["symbol"] == "AAA" and body["currency"] == "CHF" and body["base_currency"] == "CHF"
    assert body["closed"] is False and body["position_id"] and body["color_index"] in range(6)
    assert d(body["units"]) == 15 and d(body["avg_cost"]) == 110
    assert d(body["last_price"]) == 150 and d(body["value"]) == 2250
    assert d(body["cost_basis"]) == 1650 and d(body["pnl"]) == 600
    assert d(body["pnl_pct"]).quantize(Decimal("0.01")) == Decimal("36.36")
    assert d(body["today_change"]) == 45 and d(body["today_change_pct"]) == 2
    assert d(body["weight_pct"]).quantize(Decimal("0.1")) == Decimal("97.8")  # 2250 of 2300
    assert d(body["dividends_total"]) == Decimal("12.50")

    kinds = [(t["type"], t["date"], d(t["units"]), d(t["price"]), d(t["amount"])) for t in body["trades"]]
    assert kinds == [
        ("buy", "2026-03-01", 10, 100, 1000),
        ("buy", "2026-03-03", 10, 120, 1200),
        ("sell", "2026-03-10", 5, 130, 650),
        ("dividend", "2026-03-12", 0, 0, Decimal("12.50")),
    ]
    series = body["series"]
    assert series["range"] == "1M" and series["source"] == "market" and series["interval"] == "1d"
    assert len(series["points"]) == 15 and series["sparse"] is False and series["note"] is None
    assert series["points"][0] == {"date": "2026-03-01", "close": 101.0}


@pytest.mark.parametrize(
    ("key", "feed"),
    [
        ("1D", ("1d", "5m")),
        ("1W", ("5d", "30m")),
        ("1M", ("1mo", "1d")),
        ("1Y", ("1y", "1d")),
        ("ALL", ("max", "1wk")),
    ],
)
async def test_each_range_asks_the_feed_for_its_window(db, auth_client, key, feed):
    await _world(db, auth_client.user.id)
    with market([{"date": "2026-03-12 09:30", "close": Decimal(149)}]) as calls:
        body = (await auth_client.get("/api/dashboard/portfolio/holdings/AAA", params={"range": key})).json()
    assert calls == [feed] and body["series"]["range"] == key
    assert body["series"]["sparse"] is True and "few" in body["series"]["note"]  # one point: say so


async def test_empty_feed_falls_back_to_trade_prices_and_says_so(db, auth_client):
    await _world(db, auth_client.user.id)
    with market([]):
        body = (
            await auth_client.get("/api/dashboard/portfolio/holdings/AAA", params={"range": "ALL"})
        ).json()
    series = body["series"]
    assert series["source"] == "trades" and series["sparse"] is True and "returned nothing" in series["note"]
    assert [p["close"] for p in series["points"]] == [100.0, 120.0, 130.0, 150.0]  # buys, sell, last quote

    with market([]):
        recent = (
            await auth_client.get("/api/dashboard/portfolio/holdings/AAA", params={"range": "1D"})
        ).json()
    assert [p["close"] for p in recent["series"]["points"]] == [150.0]  # trades are older than a day


async def test_default_range_and_bad_inputs(db, auth_client):
    await _world(db, auth_client.user.id)
    with market([]) as calls:
        assert (await auth_client.get("/api/dashboard/portfolio/holdings/AAA")).json()["series"][
            "range"
        ] == "1M"
        assert calls == [("1mo", "1d")]
        assert (
            await auth_client.get("/api/dashboard/portfolio/holdings/AAA", params={"range": "5Y"})
        ).status_code == 422
        assert (await auth_client.get("/api/dashboard/portfolio/holdings/ZZZ")).status_code == 404
        assert (await auth_client.get("/api/dashboard/portfolio/holdings/CASH")).status_code == 404
        assert (
            await auth_client.get("/api/dashboard/portfolio/holdings/not%20a%20ticker")
        ).status_code == 404


async def test_a_sold_holding_keeps_its_history_and_colour(db, auth_client):
    uid = auth_client.user.id
    acct, rows = await _world(db, uid)
    with market([]):
        before = (await auth_client.get("/api/dashboard/portfolio/holdings/BBB")).json()
        await _log(db, uid, acct.id, "BBB", "sell", "1", "55", at(4, 1), cash="55")
        await ledger.recompute_positions(db, uid, acct.id, ["BBB"])
        await db.commit()
        after = await auth_client.get("/api/dashboard/portfolio/holdings/BBB")
    assert after.status_code == 200
    body = after.json()
    assert body["closed"] is True and body["position_id"] is None and d(body["units"]) == 0
    assert d(body["value"]) == 0 and body["avg_cost"] is None
    assert body["color_index"] == before["color_index"]
    assert [t["type"] for t in body["trades"]] == ["buy", "sell"]


async def test_holding_is_per_user_and_needs_login(db, auth_client, client, user):
    other = await user(email="other@example.com")
    await _world(db, other.id)
    with market([]):
        assert (await auth_client.get("/api/dashboard/portfolio/holdings/AAA")).status_code == 404
        assert (await client.get("/api/dashboard/portfolio/holdings/AAA")).status_code == 401


# ── trade edit and delete ─────────────────────────────────────────


async def _position(db, symbol="AAA"):
    pos = (await db.execute(select(StockPosition).where(StockPosition.symbol == symbol))).scalar_one_or_none()
    if pos is not None:
        await db.refresh(pos)
    return pos


async def test_edit_a_trade_recomputes_the_position(db, auth_client):
    _, rows = await _world(db, auth_client.user.id)
    resp = await auth_client.patch(
        f"/api/dashboard/portfolio/trades/{rows['buy2'].id}",
        json={"quantity": "4", "price": "130", "date": "2026-03-04"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["id"] == rows["buy2"].id and body["type"] == "buy" and body["symbol"] == "AAA"
    assert d(body["quantity"]) == 4 and d(body["price"]) == 130 and body["date"].startswith("2026-03-04")
    assert d(body["total"]) == 520 and d(body["total_chf"]) == 520
    pos = await _position(db)
    assert pos.quantity == 9 and pos.avg_cost_price == Decimal("108.571429")  # (10 x 100 + 4 x 130) / 14
    cash = await _position(db, "CASH")
    assert cash.quantity == Decimal("-1000") + Decimal("-520") + Decimal("650") + Decimal("12.50") - 50


async def test_edit_that_would_oversell_is_refused_and_changes_nothing(db, auth_client):
    _, rows = await _world(db, auth_client.user.id)
    url = f"/api/dashboard/portfolio/trades/{rows['buy1'].id}"
    resp = await auth_client.patch(
        f"/api/dashboard/portfolio/trades/{rows['buy2'].id}", json={"quantity": "1"}
    )
    assert resp.status_code == 200  # 11 held, 5 sold: fine
    resp = await auth_client.patch(url, json={"quantity": "1"})  # 2 bought, 5 sold
    assert resp.status_code == 409 and "negative" in resp.json()["detail"]
    pos = await _position(db)
    assert pos.quantity == 6  # (10 + 1) - 5, untouched by the refused edit


async def test_edit_validation(db, auth_client):
    _, rows = await _world(db, auth_client.user.id)
    url = f"/api/dashboard/portfolio/trades/{rows['buy1'].id}"
    assert (await auth_client.patch(url, json={"quantity": "0"})).status_code == 422
    assert (await auth_client.patch(url, json={"price": "-1"})).status_code == 422
    assert (await auth_client.patch(url, json={"date": "not a date"})).status_code == 422
    assert (await auth_client.patch(url, json={"type": "dividend"})).status_code == 400  # not in its family
    dividend = f"/api/dashboard/portfolio/trades/{rows['div'].id}"
    assert (await auth_client.patch(dividend, json={"quantity": "3"})).status_code == 400
    assert (await auth_client.patch(dividend, json={"date": "2026-03-20"})).status_code == 200


async def test_delete_a_trade_recomputes_and_refuses_when_a_sell_depends_on_it(db, auth_client):
    _, rows = await _world(db, auth_client.user.id)
    refused = await auth_client.delete(f"/api/dashboard/portfolio/trades/{rows['buy2'].id}")
    assert refused.status_code == 200  # 10 bought, 5 sold: still fine
    again = await auth_client.delete(f"/api/dashboard/portfolio/trades/{rows['buy1'].id}")
    assert again.status_code == 409 and "negative" in again.json()["detail"]
    assert (await _position(db)).quantity == 5

    sell = await auth_client.delete(f"/api/dashboard/portfolio/trades/{rows['sell'].id}")
    assert sell.status_code == 200 and sell.json() == {"status": "deleted", "id": rows["sell"].id}
    assert (await _position(db)).quantity == 10


async def test_trade_routes_are_per_user_and_guarded(db, auth_client, client, user):
    other = await user(email="other@example.com")
    _, theirs = await _world(db, other.id)
    url = f"/api/dashboard/portfolio/trades/{theirs['buy1'].id}"
    assert (await auth_client.patch(url, json={"quantity": "2"})).status_code == 404
    assert (await auth_client.delete(url)).status_code == 404
    assert (await auth_client.patch("/api/dashboard/portfolio/trades/not-an-id", json={})).status_code == 404
    assert (await client.patch(url, json={"quantity": "2"})).status_code == 401
    # a request from another origin is refused by the CSRF check even with the session cookie
    forged = await auth_client.delete(url, headers={"Origin": "https://evil.example"})
    assert forged.status_code == 403


# ── stored daily closes ───────────────────────────────────────────


async def test_daily_ranges_read_stored_closes_without_a_live_call(db, auth_client):
    await _world(db, auth_client.user.id)
    today = clock.today()  # the app's own date (Zurich), which differs from UTC just after midnight
    await daily_closes.store_closes(
        db, "AAA", "CHF", [(today - dt.timedelta(days=n), Decimal(140 + n)) for n in range(1, 13)], "feed"
    )
    await db.commit()
    for key in ("1W", "1M", "1Y", "ALL"):
        with market([{"date": "2026-03-12", "close": Decimal(1)}]) as calls:
            body = (
                await auth_client.get("/api/dashboard/portfolio/holdings/AAA", params={"range": key})
            ).json()
        # 13 stored points are enough for 1W, 1M and ALL; for 1Y they are sparse, the feed is asked
        # and has fewer (one point), so the stored series stays
        assert calls == ([("1y", "1d")] if key == "1Y" else []), key
        series = body["series"]
        assert series["source"] == "closes" and series["interval"] == "1d"
        assert series["points"][-1] == {
            "date": today.isoformat(),
            "close": 150.0,
        }  # the live price closes the line
    week = (await auth_client.get("/api/dashboard/portfolio/holdings/AAA", params={"range": "1W"})).json()
    assert len(week["series"]["points"]) >= 7 and week["series"]["sparse"] is False


async def test_first_use_backfills_from_the_feed_once(db, auth_client):
    await _world(db, auth_client.user.id)
    old = [{"date": f"2026-03-{day:02d}", "close": Decimal(100 + day)} for day in range(1, 21)]
    with market([], backfill=old):
        body = (
            await auth_client.get("/api/dashboard/portfolio/holdings/AAA", params={"range": "ALL"})
        ).json()
    assert body["series"]["source"] == "closes" and len(body["series"]["points"]) >= 20
    assert await daily_closes.stored_count(db, "AAA") == 20
    rows = (await db.execute(select(DailyClose).where(DailyClose.symbol == "AAA"))).scalars().all()
    assert {r.source for r in rows} == {"feed"} and {r.currency for r in rows} == {"CHF"}


async def test_the_days_last_quote_is_its_close_and_a_backfill_keeps_it(db):
    day = dt.datetime(2026, 5, 4, 8, tzinfo=dt.UTC)

    def quote(price, hour):
        return {"AAA": {"price": Decimal(price), "currency": "USD", "as_of": day.replace(hour=hour)}}

    await daily_closes.record_quote_closes(db, quote("100", 8))
    await daily_closes.record_quote_closes(db, quote("103.5", 20))  # later the same day: the close moves
    await daily_closes.record_quote_closes(
        db, {"AAA": {**quote("90", 21)["AAA"], "quote_fetch_failed": True}}
    )
    await daily_closes.store_closes(
        db,
        "AAA",
        "USD",
        [(day.date(), Decimal("1")), (day.date() - dt.timedelta(days=1), Decimal("99"))],
        "feed",
    )
    await db.commit()
    rows = {r.close_date: r for r in (await db.execute(select(DailyClose))).scalars().all()}
    assert rows[day.date()].close == Decimal("103.5") and rows[day.date()].source == "quote"
    assert rows[day.date() - dt.timedelta(days=1)].source == "feed"


async def test_the_portfolio_route_can_carry_the_first_holding_in_one_round_trip(db, auth_client):
    await _world(db, auth_client.user.id)
    history = [{"date": f"2026-03-{day:02d}", "close": Decimal(100 + day)} for day in range(1, 16)]
    with market(history):
        plain = (await auth_client.get("/api/dashboard/portfolio")).json()
        assert plain["holding"] is None  # nothing extra unless asked for
        body = (
            await auth_client.get(
                "/api/dashboard/portfolio", params={"include_holding": "true", "range": "1M"}
            )
        ).json()
        other = (
            await auth_client.get(
                "/api/dashboard/portfolio", params={"include_holding": "true", "holding": "BBB"}
            )
        ).json()
        stray = (
            await auth_client.get(
                "/api/dashboard/portfolio", params={"include_holding": "true", "holding": "NOPE"}
            )
        ).json()
    held = body["holding"]
    assert held["symbol"] == "AAA"  # the largest by weight
    assert held["series"]["range"] == "1M" and len(held["series"]["points"]) == 15
    assert d(held["value"]) == 2250 and held["trades"]
    assert {p["symbol"] for p in body["positions"]} == {"AAA", "BBB"}
    assert other["holding"]["symbol"] == "BBB"  # the requested one when held
    assert stray["holding"]["symbol"] == "AAA"  # an unknown symbol falls back to the largest
    # the same card as the holding route gives
    with market(history):
        direct = (
            await auth_client.get("/api/dashboard/portfolio/holdings/AAA", params={"range": "1M"})
        ).json()
    assert direct["value"] == held["value"] and direct["pnl"] == held["pnl"]
