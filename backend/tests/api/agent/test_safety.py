"""Safety rails for an AI caller: caps, all or nothing, soft delete, idempotency, never overriding the
user, pagination, rate limits."""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from app.models.agent_key import AgentIdempotency
from app.models.audit import AuditLog
from app.models.categorization import CategorizationRule
from app.models.ledger import Transaction
from app.services.agent import limits, ratelimit
from tests.api.agent import helpers


async def owned_count(db, model, user_id):
    """Rows of `model` that belong to this user. Never count a whole table: other tests, or another
    run on the same database, may have rows of their own in it."""
    stmt = select(func.count()).select_from(model).where(model.user_id == user_id)
    return (await db.execute(stmt)).scalar_one()


async def owned_idempotency_rows(db, user_id):
    rows = await db.execute(select(AgentIdempotency).where(AgentIdempotency.user_id == user_id))
    return rows.scalars().all()


async def setup_rows(db, client, n=3, **kw):
    acct = await helpers.account(db, client.user.id)
    rows = [
        await helpers.txn(db, client.user.id, acct, f"-{i + 1}.00", merchant=f"Shop {i}", **kw)
        for i in range(n)
    ]
    return acct, rows


# --- caps and all or nothing ---------------------------------------------------------------------


async def test_bulk_calls_are_capped(db, agent_client):
    client = await agent_client("write")
    cat = await helpers.category(db, client.user.id)
    too_many = [f"00000000-0000-4000-8000-{i:012d}" for i in range(limits.MAX_BULK_IDS + 1)]
    for path, body in (
        ("/api/agent/transactions/categorize", {"transaction_ids": too_many, "category_id": cat.id}),
        ("/api/agent/transactions/bulk-delete", {"transaction_ids": too_many}),
    ):
        assert (await client.post(path, json=body)).status_code == 422
    assert (
        await client.post("/api/agent/transactions/bulk-delete", json={"transaction_ids": []})
    ).status_code == 422
    doc = (await client.get("/api/agent/docs")).json()
    assert doc["limits"]["bulk_ids_max"] == limits.MAX_BULK_IDS == 100


async def test_categorize_is_all_or_nothing(db, agent_client):
    client = await agent_client("write")
    cat = await helpers.category(db, client.user.id)
    _, rows = await setup_rows(db, client)
    gone = await helpers.txn(
        db, client.user.id, await helpers.account(db, client.user.id, name="Other"), "-1.00",
        status="void", void_reason="expired",
    )  # fmt: skip
    resp = await client.post(
        "/api/agent/transactions/categorize",
        json={"transaction_ids": [rows[0].id, rows[1].id, gone.id], "category_id": cat.id},
    )
    assert resp.status_code == 409 and gone.id in resp.json()["detail"]
    for row in rows:
        await db.refresh(row)
        assert row.category_id is None
    assert await owned_count(db, AuditLog, client.user.id) == 0

    ok = await client.post(
        "/api/agent/transactions/categorize",
        json={"transaction_ids": [r.id for r in rows], "category_id": cat.id},
    )
    assert ok.status_code == 200 and ok.json()["updated"] == 3 and len(ok.json()["audit_ids"]) == 3


async def test_delete_is_all_or_nothing_and_soft(db, agent_client):
    client = await agent_client("write")
    _, rows = await setup_rows(db, client)
    bad = await client.post(
        "/api/agent/transactions/bulk-delete",
        json={"transaction_ids": [rows[0].id, "00000000-0000-4000-8000-0000000000ff"]},
    )
    assert bad.status_code == 404
    await db.refresh(rows[0])
    assert rows[0].status == "booked"

    done = await client.delete(f"/api/agent/transactions/{rows[0].id}")
    assert done.status_code == 200 and done.json()["deleted"] == 1
    await db.refresh(rows[0])
    assert rows[0].status == "void" and rows[0].void_reason == "deleted_by_user"  # soft: the row stays
    listing = (await client.get("/api/agent/transactions")).json()
    assert rows[0].id not in [t["id"] for t in listing["items"]]
    assert rows[0].id in [
        t["id"] for t in (await client.get("/api/agent/transactions?include_void=true")).json()["items"]
    ]
    assert (
        await client.delete(f"/api/agent/transactions/{rows[0].id}")
    ).status_code == 409  # already deleted

    queue = (await client.get("/api/agent/review?kind=deleted_transaction")).json()
    assert [i["id"] for i in queue["items"]] == [rows[0].id] and "restore" in queue["items"][0]["actions"]
    restored = await client.post(
        f"/api/agent/review/{rows[0].id}/resolve", json={"kind": "deleted_transaction", "action": "restore"}
    )
    assert restored.status_code == 200 and restored.json()["status"] == "booked"
    await db.refresh(rows[0])
    assert rows[0].status == "booked"
    actions = [
        a
        for (a,) in (
            await db.execute(
                select(AuditLog.action).where(AuditLog.user_id == client.user.id).order_by(AuditLog.id)
            )
        ).all()
    ]
    assert actions == ["transaction.delete", "review.restore"]


# --- never overwrite the user --------------------------------------------------------------------


async def test_agent_category_is_stored_as_agent_and_user_category_is_kept(db, agent_client):
    client = await agent_client("write")
    mine = await helpers.category(db, client.user.id, "Mine")
    other = await helpers.category(db, client.user.id, "Other")
    acct = await helpers.account(db, client.user.id)
    plain = await helpers.txn(db, client.user.id, acct, "-4.00")
    chosen = await helpers.txn(
        db, client.user.id, acct, "-5.00", merchant="Chosen", category_id=mine.id, category_source="user"
    )

    ok = await client.patch(f"/api/agent/transactions/{plain.id}", json={"category_id": other.id})
    assert ok.status_code == 200
    await db.refresh(plain)
    assert (plain.category_id, plain.category_source) == (other.id, "agent")

    refused = await client.patch(f"/api/agent/transactions/{chosen.id}", json={"category_id": other.id})
    assert refused.status_code == 409 and "override_user" in refused.json()["detail"]
    bulk = await client.post(
        "/api/agent/transactions/categorize",
        json={"transaction_ids": [plain.id, chosen.id], "category_id": other.id},
    )
    assert bulk.status_code == 409
    await db.refresh(chosen)
    assert (chosen.category_id, chosen.category_source) == (mine.id, "user")

    forced = await client.patch(
        f"/api/agent/transactions/{chosen.id}", json={"category_id": other.id, "override_user": True}
    )
    assert forced.status_code == 200
    await db.refresh(chosen)
    assert (chosen.category_id, chosen.category_source) == (other.id, "agent")
    entry = (
        (
            await db.execute(
                select(AuditLog).where(AuditLog.entity_id == chosen.id).order_by(AuditLog.id.desc())
            )
        )
        .scalars()
        .first()
    )
    assert entry.before["category_source"] == "user" and entry.after["category_source"] == "agent"


async def test_user_notes_are_kept_too(db, agent_client):
    client = await agent_client("write")
    acct = await helpers.account(db, client.user.id)
    row = await helpers.txn(db, client.user.id, acct, "-4.00", notes="mine", notes_source="user")
    assert (
        await client.patch(f"/api/agent/transactions/{row.id}", json={"notes": "agent"})
    ).status_code == 409
    assert (
        await client.patch(
            f"/api/agent/transactions/{row.id}", json={"notes": "agent", "override_user": True}
        )
    ).status_code == 200


async def test_categorize_can_create_a_rule_from_the_correction(db, agent_client):
    client = await agent_client("write")
    cat = await helpers.category(db, client.user.id)
    acct = await helpers.account(db, client.user.id)
    a = await helpers.txn(db, client.user.id, acct, "-4.00", merchant="Kiosk 1", merchant_raw="KIOSK ZH")
    b = await helpers.txn(db, client.user.id, acct, "-6.00", merchant="Kiosk 2", merchant_raw="KIOSK ZH")
    resp = await client.post(
        "/api/agent/transactions/categorize",
        json={"transaction_ids": [a.id, b.id], "category_id": cat.id, "create_rule": True},
    )
    assert resp.status_code == 200, resp.text
    rule = await db.get(CategorizationRule, resp.json()["rule_id"])
    assert (rule.match_field, rule.match_type, rule.pattern, rule.category_id, rule.created_by) == (
        "merchant_raw", "equals", "KIOSK ZH", cat.id, "agent",
    )  # fmt: skip
    assert (await client.get("/api/agent/rules")).json()["items"][0]["pattern"] == "KIOSK ZH"
    c = await helpers.txn(db, client.user.id, acct, "-1.00", merchant="Other", merchant_raw="OTHER")
    a_id, c_id, cat_id = a.id, c.id, cat.id  # a failed request expires the session's objects
    no_common = await client.post(
        "/api/agent/transactions/categorize",
        json={"transaction_ids": [a_id, c_id], "category_id": cat_id, "create_rule": True},
    )
    assert no_common.status_code == 400
    explicit = await client.patch(
        f"/api/agent/transactions/{c_id}",
        json={"category_id": cat_id, "create_rule": {"pattern": "other", "match_type": "contains"}},
    )
    assert explicit.status_code == 200 and explicit.json()["rule_id"]


async def test_rules_crud_is_audited_and_delete_is_soft(db, agent_client):
    client = await agent_client("write")
    cat = await helpers.category(db, client.user.id)
    made = await client.post("/api/agent/rules", json={"pattern": "coop", "category_id": cat.id})
    assert made.status_code == 201 and made.json()["created_by"] == "agent"
    rule_id = made.json()["id"]
    changed = await client.patch(
        f"/api/agent/rules/{rule_id}", json={"pattern": "coop pronto", "priority": 5}
    )
    assert changed.json()["pattern"] == "coop pronto" and changed.json()["priority"] == 5
    assert (
        await client.post(
            "/api/agent/rules", json={"pattern": "(a+)+", "match_type": "regex", "category_id": cat.id}
        )
    ).status_code == 400
    deleted = await client.delete(f"/api/agent/rules/{rule_id}")
    assert deleted.json()["enabled"] is False
    assert (await client.get("/api/agent/rules")).json()["items"] == []
    assert (await client.get("/api/agent/rules?include_deleted=true")).json()["total"] == 1
    assert [i for i in (await client.get("/api/agent/review")).json()["items"] if i["kind"] == "rule"] == []
    back = await client.patch(f"/api/agent/rules/{rule_id}", json={"enabled": True})
    assert back.json()["enabled"] is True and back.json()["disabled_reason"] is None
    actions = [
        a
        for (a,) in (
            await db.execute(
                select(AuditLog.action).where(AuditLog.user_id == client.user.id).order_by(AuditLog.id)
            )
        ).all()
    ]
    assert actions == ["rule.create", "rule.update", "rule.delete", "rule.update"]


async def test_manual_entry_only_on_cash_accounts(db, agent_client):
    client = await agent_client("write")
    cash = await helpers.account(db, client.user.id, "Wallet", kind="cash")
    bank = await helpers.account(db, client.user.id, "Bank")
    body = {"date": "2026-03-02", "merchant": "Bakery", "amount": "-4.50"}
    made = await client.post("/api/agent/transactions", json={"account_id": cash.id, **body})
    assert made.status_code == 201, made.text
    out = made.json()["transaction"]
    assert out["amount"] == -4.5 and out["currency"] == "CHF" and out["status"] == "booked"
    assert (
        await client.post("/api/agent/transactions", json={"account_id": bank.id, **body})
    ).status_code == 400
    assert (
        await client.post("/api/agent/transactions", json={"account_id": cash.id, **body, "currency": "EUR"})
    ).status_code == 400
    assert (
        await client.post("/api/agent/transactions", json={"account_id": cash.id, **{**body, "amount": "0"}})
    ).status_code == 422
    row = await db.get(Transaction, out["id"])
    assert row.source == "manual" and row.notes_source is None


# --- idempotency ---------------------------------------------------------------------------------


async def test_same_key_same_body_returns_the_first_result(db, agent_client):
    client = await agent_client("write")
    cash = await helpers.account(db, client.user.id, "Wallet", kind="cash")
    body = {"account_id": cash.id, "date": "2026-03-02", "merchant": "Bakery", "amount": "-4.50"}
    headers = {"Idempotency-Key": "retry-1"}
    first = await client.post("/api/agent/transactions", json=body, headers=headers)
    again = await client.post("/api/agent/transactions", json=body, headers=headers)
    assert first.status_code == again.status_code == 201
    assert again.json() == first.json()
    assert await owned_count(db, Transaction, client.user.id) == 1
    assert await owned_count(db, AuditLog, client.user.id) == 1


async def test_same_key_different_body_is_409_and_only_hashes_are_stored(db, agent_client):
    client = await agent_client("write")
    cash = await helpers.account(db, client.user.id, "Wallet", kind="cash")
    body = {"account_id": cash.id, "date": "2026-03-02", "merchant": "Bakery", "amount": "-4.50"}
    headers = {"Idempotency-Key": "plain-secret-key-123"}
    assert (await client.post("/api/agent/transactions", json=body, headers=headers)).status_code == 201
    other = await client.post("/api/agent/transactions", json={**body, "amount": "-9.00"}, headers=headers)
    assert other.status_code == 409
    assert await owned_count(db, Transaction, client.user.id) == 1
    (row,) = await owned_idempotency_rows(db, client.user.id)
    assert len(row.key_hash) == 64 and len(row.request_hash) == 64
    assert "plain-secret-key-123" not in repr((row.key_hash, row.request_hash, row.response))
    # another key is another operation
    third = await client.post(
        "/api/agent/transactions", json={**body, "amount": "-9.00"}, headers={"Idempotency-Key": "k2"}
    )
    assert third.status_code == 201


async def test_idempotency_key_expires_after_a_day_and_must_be_sane(db, agent_client):
    import datetime as dt

    client = await agent_client("write")
    cash = await helpers.account(db, client.user.id, "Wallet", kind="cash")
    body = {"account_id": cash.id, "date": "2026-03-02", "merchant": "Bakery", "amount": "-4.50"}
    headers = {"Idempotency-Key": "daily"}
    assert (await client.post("/api/agent/transactions", json=body, headers=headers)).status_code == 201
    (row,) = await owned_idempotency_rows(db, client.user.id)
    row.created_at = row.created_at - dt.timedelta(hours=limits.IDEMPOTENCY_HOURS + 1)
    await db.flush()
    again = await client.post("/api/agent/transactions", json=body, headers=headers)
    assert again.status_code == 201  # the window is over: it is a new request
    assert await owned_count(db, Transaction, client.user.id) == 2
    assert (
        await client.post("/api/agent/transactions", json=body, headers={"Idempotency-Key": "x" * 129})
    ).status_code == 422


async def test_a_failed_write_stores_nothing_and_can_be_retried(db, agent_client):
    client = await agent_client("write")
    cat = await helpers.category(db, client.user.id)
    headers = {"Idempotency-Key": "boom"}
    body = {"transaction_ids": ["00000000-0000-4000-8000-0000000000ff"], "category_id": cat.id}
    assert (
        await client.post("/api/agent/transactions/categorize", json=body, headers=headers)
    ).status_code == 404
    assert await owned_count(db, AgentIdempotency, client.user.id) == 0


# --- pagination and rate limits ------------------------------------------------------------------

LIST_ROUTES = [
    "/api/agent/transactions", "/api/agent/categories", "/api/agent/rules", "/api/agent/review",
    "/api/agent/accounts", "/api/agent/cards/statements", "/api/agent/imports", "/api/agent/budgets",
    "/api/agent/goals", "/api/agent/milestones", "/api/agent/recurring", "/api/agent/watchlist",
    "/api/agent/audit", "/api/agent/portfolio/imports",
]  # fmt: skip


@pytest.mark.parametrize("path", LIST_ROUTES)
async def test_every_list_route_caps_the_page_size(agent_client, path):
    client = await agent_client("read")
    assert (await client.get(f"{path}?limit={limits.MAX_PAGE_SIZE + 1}")).status_code == 422
    assert (await client.get(f"{path}?limit=0")).status_code == 422
    ok = await client.get(f"{path}?limit={limits.MAX_PAGE_SIZE}")
    assert ok.status_code == 200
    body = ok.json()
    assert (
        body["limit"] == limits.MAX_PAGE_SIZE and body["offset"] == 0 and "total" in body and "items" in body
    )


async def test_paging_is_stable_and_complete(db, agent_client):
    client = await agent_client("read")
    acct = await helpers.account(db, client.user.id)
    import datetime as dt

    for i in range(7):  # many rows on the same day: the order must still be total
        await helpers.txn(db, client.user.id, acct, f"-{i + 1}.00", date=dt.date(2026, 3, 1 if i < 5 else 2))
    seen: list[str] = []
    offset = 0
    while offset is not None:
        page = (await client.get(f"/api/agent/transactions?limit=3&offset={offset}")).json()
        seen += [t["id"] for t in page["items"]]
        offset = page["next_offset"]
    assert len(seen) == len(set(seen)) == 7
    everything = [t["id"] for t in (await client.get("/api/agent/transactions?limit=200")).json()["items"]]
    assert seen == everything


async def test_rate_limit_per_key_with_separate_read_and_write_buckets(db, agent_client, monkeypatch):
    monkeypatch.setattr(limits, "READ_PER_MINUTE", 3)
    monkeypatch.setattr(limits, "WRITE_PER_MINUTE", 2)
    ratelimit.reset()
    client = await agent_client("write")
    other = await agent_client("write")
    for _ in range(3):
        assert (await client.get("/api/agent/accounts")).status_code == 200
    limited = await client.get("/api/agent/accounts")
    assert limited.status_code == 429 and int(limited.headers["Retry-After"]) >= 1
    for _ in range(2):  # the write bucket is separate
        assert (await client.post("/api/agent/rules", json={})).status_code == 422
    assert (await client.post("/api/agent/rules", json={})).status_code == 429
    assert (await other.get("/api/agent/accounts")).status_code == 200  # other keys are unaffected
