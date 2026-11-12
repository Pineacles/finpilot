"""Data hues: every category and every holding has one of six colour indexes (design 2b)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from unittest.mock import patch

import pytest
from sqlalchemy import select

from app.core.errors import Invalid
from app.models.categorization import Category
from app.models.portfolio import StockPosition, StockTransaction
from app.services import colors, defaults
from app.services.portfolio import ledger
from tests.ingest.helpers import make_account


def test_least_used_takes_lowest_on_ties():
    assert colors.least_used([]) == 0
    assert colors.least_used([0, 1, 2]) == 3
    assert colors.least_used([0, 0, 1, 2, 3, 4, 5]) == 1
    assert colors.least_used([None, 7, -1]) == 0  # nothing valid in use


def test_check_index_bounds():
    assert colors.check_index(None) is None and colors.check_index(5) == 5
    with pytest.raises(Invalid):
        colors.check_index(6)


async def test_new_categories_get_least_used_index_in_turn(auth_client):
    seen = []
    for n in range(7):
        resp = await auth_client.post("/api/dashboard/categories", json={"name": f"Cat {n}"})
        assert resp.status_code == 200
        seen.append(resp.json()["color_index"])
    assert seen == [0, 1, 2, 3, 4, 5, 0]


async def test_category_create_and_update_color_index(auth_client):
    created = (
        await auth_client.post("/api/dashboard/categories", json={"name": "Fixed", "color_index": 4})
    ).json()
    assert created["color_index"] == 4

    patched = await auth_client.patch(f"/api/dashboard/categories/{created['id']}", json={"color_index": 2})
    assert patched.status_code == 200 and patched.json()["color_index"] == 2
    assert patched.json()["name"] == "Fixed"  # left out: unchanged

    renamed = await auth_client.patch(f"/api/dashboard/categories/{created['id']}", json={"name": "Renamed"})
    assert renamed.json()["name"] == "Renamed" and renamed.json()["color_index"] == 2

    assert (
        await auth_client.patch(f"/api/dashboard/categories/{created['id']}", json={"color_index": 6})
    ).status_code == 422
    assert (
        await auth_client.post("/api/dashboard/categories", json={"name": "Bad", "color_index": -1})
    ).status_code == 422


async def test_category_update_is_owner_only_and_name_unique(auth_client, user, db):
    other = await user(email="other@example.com")
    await defaults.seed_defaults(db, other.id)
    foreign_id = (
        await db.execute(select(Category.id).where(Category.user_id == other.id).limit(1))
    ).scalar_one()
    resp = await auth_client.patch(f"/api/dashboard/categories/{foreign_id}", json={"color_index": 1})
    assert resp.status_code == 404

    await auth_client.post("/api/dashboard/categories", json={"name": "One"})
    two = (await auth_client.post("/api/dashboard/categories", json={"name": "Two"})).json()
    clash = await auth_client.patch(f"/api/dashboard/categories/{two['id']}", json={"name": "One"})
    assert clash.status_code == 409


async def test_seeded_categories_have_hues_and_design_defaults(auth_client, db):
    await defaults.seed_defaults(db, auth_client.user.id)
    rows = (await auth_client.get("/api/dashboard/categories")).json()
    by_name = {r["name"]: r["color_index"] for r in rows}
    assert all(0 <= v <= 5 for v in by_name.values())
    assert by_name["Groceries"] == 2 and by_name["Transport"] == 0 and by_name["Shopping"] == 5


async def _buy(db, user_id, account_id, symbol, day):
    db.add(
        StockTransaction(
            user_id=user_id,
            account_id=account_id,
            symbol=symbol,
            type="buy",
            quantity=Decimal(1),
            price=Decimal(10),
            currency="CHF",
            executed_at=dt.datetime(2026, 3, day, tzinfo=dt.UTC),
        )
    )
    await db.flush()


async def test_holding_colors_follow_first_buy_order_and_survive_a_sell(db, user_id):
    acct = await make_account(db, user_id, name="Depot", kind="broker", iban=None)
    for day, symbol in ((3, "CCC"), (1, "AAA"), (2, "BBB")):
        await _buy(db, user_id, acct.id, symbol, day)
    await ledger.recompute_positions(db, user_id, acct.id, ["AAA", "BBB", "CCC"])
    hues = await colors.ensure_holding_colors(db, user_id, ["AAA", "BBB", "CCC", "CASH"])
    assert hues == {"AAA": 0, "BBB": 1, "CCC": 2}

    # a full sell deletes the position row, the colour stays and comes back with a re-buy
    db.add(
        StockTransaction(
            user_id=user_id,
            account_id=acct.id,
            symbol="BBB",
            type="sell",
            quantity=Decimal(1),
            price=Decimal(11),
            currency="CHF",
            executed_at=dt.datetime(2026, 4, 1, tzinfo=dt.UTC),
        )
    )
    await db.flush()
    await ledger.recompute_positions(db, user_id, acct.id, ["BBB"])
    assert await colors.ensure_holding_colors(db, user_id, ["BBB"]) == {"BBB": 1}
    await _buy(db, user_id, acct.id, "DDD", 5)
    await ledger.recompute_positions(db, user_id, acct.id, ["DDD"])
    # BBB is no longer held: its hue 1 is free, so the new holding takes it before any shared hue
    assert (await colors.ensure_holding_colors(db, user_id, ["DDD"]))["DDD"] == 1


async def test_portfolio_response_and_position_patch_carry_color(db, auth_client):
    user_id = auth_client.user.id
    acct = await make_account(db, user_id, name="Depot", kind="broker", iban=None)
    await _buy(db, user_id, acct.id, "AAA", 1)
    await ledger.recompute_positions(db, user_id, acct.id, ["AAA"])
    position = (await db.execute(select(StockPosition))).scalars().one()

    with (
        patch("app.services.portfolio.valuation.get_quotes_batch", return_value={}),
        patch("app.services.portfolio.valuation.get_fx_rate", return_value=1.0),
        patch("app.services.portfolio.valuation.get_history", return_value=[]),
    ):
        before = (await auth_client.get("/api/dashboard/portfolio")).json()
        assert before["positions"][0]["color_index"] == 0

        resp = await auth_client.patch(f"/api/dashboard/portfolio/{position.id}", json={"color_index": 4})
        assert resp.status_code == 200
        after = (await auth_client.get("/api/dashboard/portfolio")).json()
        assert after["positions"][0]["color_index"] == 4
        bad = await auth_client.patch(f"/api/dashboard/portfolio/{position.id}", json={"color_index": 9})
        assert bad.status_code == 422


async def test_database_refuses_an_out_of_range_hue(db, user_id):
    from sqlalchemy.exc import IntegrityError

    from app.models.categorization import Category
    from app.models.portfolio import HoldingColor

    for row in (
        Category(user_id=user_id, name="Bad", type="expense", color_index=6),
        HoldingColor(user_id=user_id, symbol="ZZZ", color_index=-1),
    ):
        try:
            async with db.begin_nested():
                db.add(row)
                await db.flush()
        except IntegrityError:
            continue
        raise AssertionError("an out-of-range color_index was accepted")


async def test_holding_hues_of_sold_symbols_are_reused_before_shared_ones(db, auth_client):
    uid = auth_client.user.id
    acct = await make_account(db, uid, name="Depot", kind="broker", iban=None)
    for symbol in ["AA", "BB", "CC", "DD", "EE", "FF"]:
        db.add(
            StockPosition(
                user_id=uid,
                account_id=acct.id,
                symbol=symbol,
                name=symbol,
                quantity=Decimal(1),
                avg_cost_price=Decimal(1),
                currency="CHF",
            )
        )
    await db.flush()
    first = await colors.ensure_holding_colors(db, uid, ["AA", "BB", "CC", "DD", "EE", "FF"])
    assert sorted(first.values()) == [0, 1, 2, 3, 4, 5]
    # CC is sold (position gone, hue kept); a new holding takes its free hue, not a shared one
    await db.delete(
        (await db.execute(select(StockPosition).where(StockPosition.symbol == "CC"))).scalar_one()
    )
    await db.flush()
    db.add(
        StockPosition(
            user_id=uid,
            account_id=acct.id,
            symbol="GG",
            name="GG",
            quantity=Decimal(1),
            avg_cost_price=Decimal(1),
            currency="CHF",
        )
    )
    await db.flush()
    again = await colors.ensure_holding_colors(db, uid, ["GG"])
    assert again["GG"] == first["CC"]
    assert (await colors.ensure_holding_colors(db, uid, ["CC"]))["CC"] == first["CC"]  # CC keeps its own


async def test_holding_colors_survive_a_concurrent_insert(db, auth_client):
    """Another request inserted the symbol's colour first: ours is not an error and agrees with it."""
    from app.models.portfolio import HoldingColor

    uid = auth_client.user.id
    original = colors._holding_colors
    calls = {"n": 0}

    async def stale_then_real(db_, user_id):
        calls["n"] += 1
        if calls["n"] == 1:  # the first read does not see the row the other request commits next
            db_.add(HoldingColor(user_id=user_id, symbol="RACE", color_index=4))
            await db_.flush()
            return {}
        return await original(db_, user_id)

    with patch.object(colors, "_holding_colors", stale_then_real):
        got = await colors.ensure_holding_colors(db, uid, ["RACE"])
    assert got == {"RACE": 4}
    rows = (await db.execute(select(HoldingColor).where(HoldingColor.symbol == "RACE"))).scalars().all()
    assert len(rows) == 1


async def test_category_icon_and_color_are_bounded(auth_client):
    created = (await auth_client.post("/api/dashboard/categories", json={"name": "Bounds"})).json()
    url = f"/api/dashboard/categories/{created['id']}"
    ok = await auth_client.patch(url, json={"icon": "shopping-cart", "color": "#1a2B3c"})
    assert ok.status_code == 200 and ok.json()["color"] == "#1a2B3c"
    for bad in (
        {"icon": "x" * 51},
        {"color": "red"},
        {"color": "#12345"},
        {"color": "#1234567"},
        {"color": "#12345g"},
        {"color": "1a2b3c"},
    ):
        assert (await auth_client.patch(url, json=bad)).status_code == 422, bad
    assert (await auth_client.patch(url, json={"icon": "x" * 50})).status_code == 200
    assert (
        await auth_client.post("/api/dashboard/categories", json={"name": "Long", "icon": "x" * 51})
    ).status_code == 422
    assert (
        await auth_client.post("/api/dashboard/categories", json={"name": "Hex", "color": "nothex"})
    ).status_code == 422
