"""The dashboard and the agent API call the same services: the same filter gives the same rows."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from app.models.ledger import Notification
from tests.api.agent import helpers

D = dt.date


async def seed(db, uid):
    bank = await helpers.account(db, uid, "Main")
    card = await helpers.account(db, uid, "Visa", kind="card")
    food = await helpers.category(db, uid, "Food")
    fun = await helpers.category(db, uid, "Fun")
    for i in range(12):  # several rows on the same day, two accounts, two categories
        await helpers.txn(
            db, uid, bank if i % 2 else card, f"-{i + 1}.00", merchant=f"Shop {i % 4}",
            date=D(2026, 3, 1 + i // 3), category_id=food.id if i % 3 else fun.id,
        )  # fmt: skip
    await helpers.txn(
        db, uid, bank, "-70.00", merchant="Old", date=D(2026, 1, 4), status="void", void_reason="expired"
    )
    return {"food": food, "fun": fun}


def without_currency(item: dict) -> dict:
    return {k: v for k, v in item.items() if k != "currency"}


FILTERS = [
    {},
    {"from_date": "2026-03-02", "to_date": "2026-03-03"},
    {"search": "shop 1"},
    {"limit": "5"},
    {"limit": "5", "offset": "5"},
    {"from_date": "2026-03-01", "limit": "3", "offset": "2"},
]


@pytest.mark.parametrize("flt", FILTERS, ids=lambda f: "&".join(f"{k}={v}" for k, v in f.items()) or "none")
async def test_ui_and_agent_transaction_list_identical(db, auth_client, key_for, flt):
    world = await seed(db, auth_client.user.id)
    agent = await key_for(auth_client.user, "read")
    for extra in ({}, {"category_id": world["food"].id}):
        params = {**flt, **extra}
        ui = (await auth_client.get("/api/dashboard/transactions", params=params)).json()
        ag = (await agent.get("/api/agent/transactions", params=params)).json()
        # The dashboard list alone carries the bank's own text (the agent must not: prompt injection) and
        # the category's source and confidence (what Undo of a bulk category change puts back).
        dashboard_only = (
            "description",
            "merchant_raw",
            "counterparty_name",
            "category_source",
            "category_confidence",
            "derived",
        )
        for row in ui:
            assert set(dashboard_only) <= set(row)
            for k in dashboard_only:
                del row[k]
        assert [t["id"] for t in ag["items"]] == [t["id"] for t in ui]
        assert ag["items"] == ui  # same fields, same order, same rounding
        assert ui, params


async def test_ui_and_agent_agree_on_hidden_rows_and_the_total(db, auth_client, key_for):
    await seed(db, auth_client.user.id)
    agent = await key_for(auth_client.user, "read")
    ui = (await auth_client.get("/api/dashboard/transactions", params={"limit": 200})).json()
    ag = (await agent.get("/api/agent/transactions", params={"limit": 200})).json()
    assert len(ui) == ag["total"] == 12  # the expired row is hidden on both
    assert "Old" not in {t["merchant"] for t in ag["items"]}
    with_void = (await agent.get("/api/agent/transactions", params={"include_void": "true"})).json()
    assert with_void["total"] == 13


async def test_ui_and_agent_account_lists_identical(db, auth_client, key_for):
    uid = auth_client.user.id
    await seed(db, uid)
    await helpers.account(db, uid, "Wallet", kind="cash")
    agent = await key_for(auth_client.user, "read")
    ui = (await auth_client.get("/api/dashboard/accounts")).json()
    ag = (await agent.get("/api/agent/accounts")).json()
    assert [a["id"] for a in ag["items"]] == [a["id"] for a in ui] and len(ui) == 3
    assert ag["items"] == ui
    assert all(a["currency"] == "CHF" for a in ag["items"])


async def test_ui_and_agent_review_queue_identical(db, auth_client, key_for):
    uid = auth_client.user.id
    acct = await helpers.account(db, uid)
    for i in range(4):
        await helpers.txn(
            db, uid, acct, f"-{i + 1}.00", needs_review=True, review_reason="possible_duplicate"
        )
    await helpers.txn(db, uid, acct, "-9.00", status="void", void_reason="deleted_by_user")
    db.add(
        Notification(
            user_id=uid, source="viseca_push", external_id="u1", status="unparsed", parser_version=1,
            event_at=dt.datetime(2026, 3, 9, tzinfo=dt.UTC), received_at=dt.datetime(2026, 3, 9, tzinfo=dt.UTC),
        )
    )  # fmt: skip
    await db.flush()
    agent = await key_for(auth_client.user, "read")
    ui = (await auth_client.get("/api/review")).json()
    ag = (await agent.get("/api/agent/review", params={"limit": 200})).json()
    assert [i["id"] for i in ag["items"]] == [i["id"] for i in ui["items"]]
    assert ag["counts"] == ui["counts"]
    assert [without_currency(i) for i in ag["items"]] == ui["items"]  # the agent's items add the currency
    assert {i["currency"] for i in ag["items"] if i["account_id"]} == {"CHF"}
    # pages of the agent list concatenate to the dashboard's queue
    pages, offset = [], 0
    while offset is not None:
        page = (await agent.get("/api/agent/review", params={"limit": 2, "offset": offset})).json()
        pages += [i["id"] for i in page["items"]]
        offset = page["next_offset"]
    assert pages == [i["id"] for i in ui["items"]]


async def test_ui_and_agent_cards_budgets_and_summaries_agree(db, auth_client, key_for):
    from app.models.planning import Budget

    uid = auth_client.user.id
    world = await seed(db, uid)
    db.add(
        Budget(
            user_id=uid,
            name="Food",
            amount=Decimal("100"),
            period="monthly",
            start_date=D(2026, 3, 1),
            category_id=world["food"].id,
        )
    )
    await db.flush()
    agent = await key_for(auth_client.user, "read")
    ui_budgets = (await auth_client.get("/api/dashboard/budgets")).json()
    agent_budgets = (await agent.get("/api/agent/budgets")).json()["items"]
    assert [without_currency(b) for b in agent_budgets] == ui_budgets and agent_budgets[0][
        "currency"
    ] == "CHF"
    ui_cats = (await auth_client.get("/api/dashboard/categories")).json()
    assert (await agent.get("/api/agent/categories")).json()["items"] == ui_cats
    summary = (await agent.get("/api/agent/summary?month=2026-03")).json()
    stats = (await auth_client.get("/api/dashboard/stats/monthly", params={"year": 2026, "month": 3})).json()
    assert (
        summary["expenses"] == stats["summary"]["expenses"]
        and summary["income"] == stats["summary"]["income"]
    )
