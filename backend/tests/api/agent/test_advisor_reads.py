"""Agent reads for an adviser: portfolio allocation and performance, monthly net worth history. Synthetic data only."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from app.core.clock import today
from app.services.agent import advisor_reads
from tests.api.agent import helpers

ALLOCATION = "/api/agent/portfolio/allocation"
PERFORMANCE = "/api/agent/portfolio/performance"
NET_WORTH = "/api/agent/net-worth/history"
D = dt.timedelta


def position(symbol, value, asset_type="equity", currency="CHF", name=None):
    return {
        "symbol": symbol,
        "name": name or f"{symbol} Corp",
        "market_value": Decimal(value),
        "asset_type": asset_type,
        "currency": currency,
    }


def portfolio(positions, cash="500"):
    return {
        "base_currency": "CHF",
        "cash_balance": Decimal(cash),
        "positions": positions,
        "warnings": ["Price for XYZ is stale"],
    }


async def test_allocation_groups_by_type_currency_and_holding(db, agent_client, monkeypatch):
    async def fake(_db, _uid):
        return portfolio(
            [
                position("AAA", "600"),
                position("BBB", "300", "etf", "USD"),
                position("CCC", "100", "etf", "USD"),
            ]
        )

    monkeypatch.setattr(advisor_reads.valuation, "get_portfolio", fake)
    client = await agent_client("read")
    res = await client.get(ALLOCATION)
    assert res.status_code == 200, res.text
    body = res.json()
    assert (
        body["invested_value"] == 1000.0 and body["cash_balance"] == 500.0 and body["base_currency"] == "CHF"
    )
    types = {s["key"]: s for s in body["by_asset_type"]}
    assert (
        types["equity"]["weight_pct"] == 60.0
        and types["etf"]["value"] == 400.0
        and types["etf"]["holdings"] == 2
    )
    assert [s["key"] for s in body["by_currency"]] == ["CHF", "USD"]
    assert [s["key"] for s in body["by_holding"]] == ["AAA", "BBB", "CCC"]
    assert body["by_holding"][0]["label"] == "AAA Corp"
    assert sum(s["weight_pct"] for s in body["by_holding"]) == 100.0
    assert body["warnings"] == ["Price for XYZ is stale"]


async def test_allocation_without_holdings_is_empty_and_scoped(db, agent_client):
    client = await agent_client("read")
    body = (await client.get(ALLOCATION)).json()
    assert body["invested_value"] == 0 and body["by_holding"] == [] and body["by_asset_type"] == []
    assert (await (await agent_client("write")).get(ALLOCATION)).status_code == 200


def timeline(start, days, value0=1000, growth=2, deposit_on=None):
    points, cost = [], Decimal(value0)
    for i in range(days + 1):
        day = start + D(days=i)
        if deposit_on is not None and i == deposit_on:
            cost += 500
        value = Decimal(value0) + growth * i + (500 if deposit_on is not None and i >= deposit_on else 0)
        points.append({"date": day.isoformat(), "value": value, "cost": cost, "pnl": value - cost})
    return points


async def test_performance_periods_separate_gain_from_deposits(db, agent_client, monkeypatch):
    start = today() - D(days=400)
    points = timeline(start, 400, deposit_on=380)  # 500 deposited 20 days ago

    async def fake(_db, _uid):
        return points

    monkeypatch.setattr(advisor_reads.timeline_svc, "build_value_timeline", fake)
    client = await agent_client("read")
    body = (await client.get(PERFORMANCE)).json()
    by = {p["period"]: p for p in body["periods"]}
    assert set(by) == {"1m", "3m", "6m", "ytd", "1y", "all"}
    month = by["1m"]
    assert month["net_contributions"] == 500.0
    assert month["value_change"] == 500 + 2 * 30 and month["pnl_change"] == 60.0
    assert month["pnl_change_pct"] == round(60 / (month["value_start"] + 500) * 100, 2)
    assert by["all"]["from_date"] == start.isoformat() and by["all"]["to_date"] == today().isoformat()
    assert body["timeline"] == [] and body["timeline_points_total"] == 401
    with_line = (await client.get(PERFORMANCE, params={"timeline": "true"})).json()["timeline"]
    assert len(with_line) <= 120 and with_line[0]["date"] == start.isoformat()
    assert with_line[-1]["date"] == today().isoformat()


async def test_performance_leaves_out_periods_longer_than_the_history(db, agent_client, monkeypatch):
    points = timeline(today() - D(days=50), 50)

    async def fake(_db, _uid):
        return points

    monkeypatch.setattr(advisor_reads.timeline_svc, "build_value_timeline", fake)
    client = await agent_client("read")
    body = (await client.get(PERFORMANCE)).json()
    assert [p["period"] for p in body["periods"]] == ["1m", "all"]
    assert (await (await agent_client("read")).get(PERFORMANCE)).status_code == 200


async def test_performance_without_trades_is_empty(db, agent_client):
    client = await agent_client("read")
    body = (await client.get(PERFORMANCE, params={"timeline": "true"})).json()
    assert body["periods"] == [] and body["timeline"] == [] and body["first_date"] is None


async def test_net_worth_history_keeps_each_months_last_day(db, agent_client, auth_client, key_for):
    uid = auth_client.user.id
    agent = await key_for(auth_client.user, "read")
    acct = await helpers.account(db, uid, opening_balance=Decimal("1000"))
    first = today().replace(day=1)
    prev = (first - D(days=1)).replace(day=1)
    older = (prev - D(days=1)).replace(day=1)
    await helpers.txn(db, uid, acct, "200", merchant="Pay", date=older.replace(day=5))
    await helpers.txn(db, uid, acct, "-50", merchant="Shop", date=older.replace(day=20))
    await helpers.txn(db, uid, acct, "300", merchant="Pay", date=prev.replace(day=6))
    res = await agent.get(NET_WORTH, params={"months": 3})
    assert res.status_code == 200, res.text
    body = res.json()
    months = {m["month"]: m for m in body["months"]}
    assert body["currency"] and list(months) == sorted(months)
    assert months[older.strftime("%Y-%m")]["net_worth"] == 1150.0
    assert months[older.strftime("%Y-%m")]["change"] is None
    assert (
        months[prev.strftime("%Y-%m")]["net_worth"] == 1450.0
        and months[prev.strftime("%Y-%m")]["change"] == 300.0
    )
    now = months[first.strftime("%Y-%m")]
    assert now["running"] is True and now["bank"] == 1450.0 and now["date"] == today().isoformat()
    ui = (await auth_client.get("/api/dashboard/stats/net-worth", params={"days": 365})).json()
    assert body["months"][-1]["net_worth"] == ui["points"][-1]["net_worth"]


async def test_net_worth_history_validates_months_and_is_per_user(db, agent_client):
    client = await agent_client("read")
    for months in (0, 121):
        assert (await client.get(NET_WORTH, params={"months": months})).status_code == 422
    other = await agent_client("write")
    await helpers.account(db, other.user.id, opening_balance=Decimal("777"))
    assert all(m["net_worth"] == 0 for m in (await client.get(NET_WORTH)).json()["months"])
