"""Another user's ids on the agent API answer 404 (never 403, which would reveal the id exists)
and change nothing. Replaces the old direct-handler scoping tests and the agent half of the shared
ownership matrix."""

from __future__ import annotations

import pytest
from sqlalchemy import text

from app.models.categorization import CategorizationRule
from tests.api.agent import helpers

TABLES = ["transactions", "categorization_rules", "categories", "audit_log", "agent_idempotency"]


async def snapshot(db):
    return {
        t: [tuple(r) for r in (await db.execute(text(f"SELECT * FROM {t} ORDER BY 1"))).all()] for t in TABLES
    }


async def world(db, owner_id):
    acct = await helpers.account(db, owner_id, name=f"Cash {owner_id[:4]}", kind="cash")
    cat = await helpers.category(db, owner_id, f"Food {owner_id[:4]}")
    row = await helpers.txn(db, owner_id, acct, "-10.00")
    rule = CategorizationRule(
        user_id=owner_id,
        match_field="merchant_raw",
        match_type="contains",
        pattern="x",
        category_id=cat.id,
        created_by="user",
    )
    db.add(rule)
    await db.flush()
    return {"account": acct.id, "category": cat.id, "txn": row.id, "rule": rule.id}


CASES = [
    ("get-foreign-txn", "GET", "/transactions/{f_txn}", None),
    ("patch-foreign-txn", "PATCH", "/transactions/{f_txn}", {"notes": "x"}),
    ("patch-own-txn-foreign-category", "PATCH", "/transactions/{m_txn}", {"category_id": "{f_category}"}),
    ("delete-foreign-txn", "DELETE", "/transactions/{f_txn}", None),
    ("bulk-delete-mixed", "POST", "/transactions/bulk-delete", {"transaction_ids": ["{m_txn}", "{f_txn}"]}),
    (
        "categorize-mixed",
        "POST",
        "/transactions/categorize",
        {"transaction_ids": ["{m_txn}", "{f_txn}"], "category_id": "{m_category}"},
    ),
    (
        "categorize-foreign-category",
        "POST",
        "/transactions/categorize",
        {"transaction_ids": ["{m_txn}"], "category_id": "{f_category}"},
    ),
    (
        "create-foreign-account",
        "POST",
        "/transactions",
        {"account_id": "{f_account}", "date": "2026-03-01", "merchant": "X", "amount": "-1"},
    ),
    ("patch-foreign-rule", "PATCH", "/rules/{f_rule}", {"pattern": "y"}),
    ("delete-foreign-rule", "DELETE", "/rules/{f_rule}", None),
    (
        "create-rule-foreign-category",
        "POST",
        "/rules",
        {"pattern": "p", "category_id": "{f_category}"},
    ),
    (
        "resolve-foreign-txn",
        "POST",
        "/review/{f_txn}/resolve",
        {"kind": "transaction", "action": "dismiss"},
    ),
    ("get-malformed-id", "GET", "/transactions/not-a-uuid", None),
]


def fill(value, ctx):
    if isinstance(value, str):
        for k, v in ctx.items():
            value = value.replace("{" + k + "}", v)
        return value
    if isinstance(value, dict):
        return {k: fill(v, ctx) for k, v in value.items()}
    if isinstance(value, list):
        return [fill(v, ctx) for v in value]
    return value


@pytest.mark.parametrize("case", CASES, ids=[c[0] for c in CASES])
async def test_foreign_id_is_404_and_changes_nothing(db, agent_client, user, case):
    client = await agent_client("write")
    victim = await user()
    ctx = {f"f_{k}": v for k, v in (await world(db, victim.id)).items()}
    ctx.update({f"m_{k}": v for k, v in (await world(db, client.user.id)).items()})
    _, method, path, body = case
    before = await snapshot(db)
    resp = await client.request(method, "/api/agent" + fill(path, ctx), json=fill(body, ctx))
    assert resp.status_code == 404, (resp.status_code, resp.text)
    assert await snapshot(db) == before


async def test_owner_can_use_the_same_routes(db, agent_client):
    """Control: the 404s above are about ownership, not broken routes."""
    client = await agent_client("write")
    mine = await world(db, client.user.id)
    assert (await client.get(f"/api/agent/transactions/{mine['txn']}")).status_code == 200
    assert (await client.delete(f"/api/agent/transactions/{mine['txn']}")).status_code == 200
