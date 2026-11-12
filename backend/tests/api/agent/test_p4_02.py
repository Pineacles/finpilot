"""P4-02: the overview, new filters, provenance, owed_estimated, server-side undo, clearing a category,
the dry-run statement preview, review by id and the bulk lookup. Synthetic data only."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import func, select, text

from app.models.agent_key import AgentUndo
from app.models.categorization import CategorizationRule
from app.models.ledger import ImportBatch, MailCursor, Notification
from tests.api.agent import helpers
from tests.ingest.helpers import camt, entry

D = dt.date


def upload(data: bytes, name: str = "statement.xml"):
    return {"file": (name, data, "application/xml")}


# --------------------------------------------------------------------------- overview


async def test_overview_is_one_call_with_every_number_reproducible(db, agent_client):
    client = await agent_client("read")
    uid = client.user.id
    today = D.today()
    bank = await helpers.account(db, uid, "Bank", reconciled_through=today - dt.timedelta(days=3))
    card = await helpers.account(db, uid, "Visa", kind="card", institution="viseca")
    food = await helpers.category(db, uid, "Food")
    await helpers.txn(db, uid, bank, "-50.00", date=today, category_id=food.id, merchant="Shop")
    await helpers.txn(db, uid, card, "-30.00", date=today, status="pending", source="live", merchant="Cafe")
    await helpers.txn(
        db, uid, card, "-20.00", date=today, status="pending", source="live", amount_estimated=True
    )
    db.add(MailCursor(user_id=uid, mailbox="INBOX", uidvalidity=1, last_uid=1, failure_count=5))
    await db.flush()

    page = (await client.get("/api/agent/overview?latest=2")).json()
    sp = page["spending"]
    assert sp["currency"] == "CHF" and sp["spending"] == 100.0 and sp["estimated_spending"] == 20.0
    assert sp["spending_filter"]["direction"] == "spending"
    assert sp["pace_vs_trailing_3m"]["baseline"] == 0.0 and sp["pace_vs_last_year"]["baseline"] == 0.0
    (c,) = page["cards"]
    assert (c["owed"], c["owed_booked"], c["owed_pending"], c["owed_estimated"]) == (50.0, 0.0, 50.0, 20.0)
    assert c["estimated_filter"] == {
        "account_id": card.id,
        "status": "pending",
        "kind": "regular",
        "estimated": "true",
    }
    assert page["waiting"]["mail_connection_failing"] is True
    assert page["waiting"]["review_by_kind"].get("mail_connection") == 1
    assert len(page["latest_transactions"]) == 2 and page["latest_transactions"][0]["status"] in (
        "booked",
        "pending",
    )
    accounts = {a["name"]: a for a in page["accounts"]}
    assert accounts["Bank"]["complete_through"] == (today - dt.timedelta(days=3)).isoformat()
    assert accounts["Visa"]["complete_through"] is None
    # the card's pending filter reproduces the pending number through the transactions route
    rows = (await client.get("/api/agent/transactions", params=c["estimated_filter"])).json()
    assert [r["amount"] for r in rows["items"]] == [-20.0]
    assert page["net_worth"]["bank_card_change_month"] == -100.0
    assert (await client.get("/api/agent/overview?month=nope")).status_code == 400


async def test_overview_budgets_are_ok_watch_or_over(db, agent_client):
    from app.models.planning import Budget

    client = await agent_client("read")
    uid = client.user.id
    today = D.today()
    bank = await helpers.account(db, uid)
    cats = [await helpers.category(db, uid, n) for n in ("A", "B", "C")]
    for cat, spent, limit in zip(cats, ("10", "85", "150"), ("100", "100", "100"), strict=True):
        await helpers.txn(db, uid, bank, f"-{spent}", date=today, category_id=cat.id)
        db.add(
            Budget(
                user_id=uid, name=cat.name, category_id=cat.id, amount=Decimal(limit), currency="CHF",
                period="monthly", start_date=today.replace(day=1),
            )
        )  # fmt: skip
    await db.flush()
    page = (await client.get("/api/agent/overview")).json()
    assert {b["name"]: b["status"] for b in page["budgets"]} == {"A": "ok", "B": "watch", "C": "over"}
    assert page["budget_pace"]["budget_total"] == 300.0 and page["budget_pace"]["spent"] == 245.0


async def test_cards_route_and_accounts_carry_owed_estimated(db, agent_client):
    client = await agent_client("read")
    uid = client.user.id
    card = await helpers.account(db, uid, "Visa", kind="card")
    await helpers.txn(db, uid, card, "-40.00", status="pending", source="live", amount_estimated=True)
    await helpers.txn(db, uid, card, "-10.00", status="pending", source="live")
    await helpers.txn(db, uid, card, "-5.00")
    (acct,) = (await client.get("/api/agent/accounts")).json()["items"]
    assert (acct["owed"], acct["owed_pending"], acct["owed_confirmed"], acct["owed_estimated"]) == (
        55.0, 50.0, 5.0, 40.0,
    )  # fmt: skip
    (c,) = (await client.get("/api/agent/cards")).json()["items"]
    assert c["owed_estimated"] == 40.0 and c["owed_booked"] == 5.0 and c["latest_bill"] is None
    review = (await client.get("/api/agent/monthly-review?month=2026-03")).json()
    assert review["card_owed"][0]["owed_estimated"] == 40.0


# --------------------------------------------------------------------------- filters


async def test_transaction_filters_estimated_status_kind_source_review(db, agent_client, auth_client):
    client = await agent_client("read")
    uid = client.user.id
    acct = await helpers.account(db, uid)
    est = await helpers.txn(db, uid, acct, "-1.00", status="pending", source="live", amount_estimated=True)
    await helpers.txn(db, uid, acct, "-2.00", category_source="user")
    await helpers.txn(db, uid, acct, "-3.00", kind="transfer", needs_review=True)

    async def ids(**params):
        return [r["id"] for r in (await client.get("/api/agent/transactions", params=params)).json()["items"]]

    assert await ids(estimated="true") == [est.id]
    assert len(await ids(estimated="false")) == 2
    assert await ids(status="pending") == [est.id]
    assert len(await ids(category_source="user")) == 1
    assert len(await ids(kind="transfer", needs_review="true")) == 1
    assert (await client.get("/api/agent/transactions?category_source=nope")).status_code == 422


async def test_the_shared_service_filters_work_on_the_dashboard_route_too(db, auth_client):
    uid = auth_client.user.id
    acct = await helpers.account(db, uid)
    est = await helpers.txn(db, uid, acct, "-1.00", status="pending", source="live", amount_estimated=True)
    await helpers.txn(db, uid, acct, "-2.00")
    rows = (await auth_client.get("/api/dashboard/transactions?estimated=true")).json()
    assert [r["id"] for r in rows] == [est.id]
    assert (
        len((await auth_client.get("/api/dashboard/transactions")).json()) == 2
    )  # unchanged without filters


# --------------------------------------------------------------------------- provenance


async def test_transaction_provenance(db, agent_client):
    client = await agent_client("read")
    uid = client.user.id
    acct = await helpers.account(db, uid)
    batch = ImportBatch(
        user_id=uid, account_id=acct.id, connector="valiant_camt053", filename="../my statement (1).xml",
        file_sha256="a" * 64, size_bytes=1, status="committed", period_start=D(2026, 3, 1),
        period_end=D(2026, 3, 31), reconciliation="balanced",
    )  # fmt: skip
    db.add(batch)
    await db.flush()
    row = await helpers.txn(
        db, uid, acct, "-19.40", source="valiant_camt053", external_ref="R1", import_batch_id=batch.id,
        category_source="rule", source_refs={"viseca_push": "n-1"}, original_amount=Decimal("20.00"),
        original_currency="EUR", amount_estimated=False,
        merge_log=[
            {
                "at": "2026-03-12T10:00:00+00:00",
                "batch_id": batch.id,
                "previous": {"amount": "-19.00", "booking_date": None, "status": "pending", "kind": "regular"},
                "applied": {"amount": "-19.40", "booking_date": "2026-03-10"},
                "match": {"score": "0.95", "reasons": ["amount", "date"], "review_reason": None},
                "estimate_replaced": {"amount": "-19.00", "currency": "CHF"},
            }
        ],
    )  # fmt: skip
    db.add(
        Notification(
            user_id=uid, account_id=acct.id, source="viseca_push", external_id="n-1",
            event_at=dt.datetime(2026, 3, 9, tzinfo=dt.UTC), received_at=dt.datetime(2026, 3, 9, tzinfo=dt.UTC),
            status="matched", transaction_id=row.id, parser_version=1, raw_text_enc="SECRET-RAW",
        )
    )  # fmt: skip
    await db.flush()
    body = (await client.get(f"/api/agent/transactions/{row.id}")).json()
    assert body["id"] == row.id and body["amount"] == -19.4  # the list shape stays
    p = body["provenance"]
    assert p["source"] == "valiant_camt053" and p["source_refs"] == {"viseca_push": "n-1"}
    assert p["category_source"] == "rule" and p["original_currency"] == "EUR"
    assert p["import_batch"]["file_name"] == "my_statement__1_.xml"  # path and spaces gone
    assert p["import_batch"]["period_end"] == "2026-03-31"
    (n,) = p["notifications"]
    assert set(n) == {"id", "source", "received_at", "status"} and "SECRET" not in str(body)
    (event,) = p["merge_history"]
    assert event["event"] == "merged" and event["replaced"]["amount"] == {"was": "-19.00", "now": "-19.40"}
    assert event["why"]["reasons"] == ["amount", "date"] and event["estimate_replaced"]["amount"] == "-19.00"


async def test_lookup_returns_many_rows_and_reports_missing(db, agent_client):
    client = await agent_client("read")
    mine = await agent_client("read")
    uid = client.user.id
    acct = await helpers.account(db, uid)
    a = await helpers.txn(db, uid, acct, "-1.00")
    b = await helpers.txn(db, uid, acct, "-2.00", status="void")
    other_acct = await helpers.account(db, mine.user.id)
    foreign = await helpers.txn(db, mine.user.id, other_acct, "-9.00")
    res = await client.post(
        "/api/agent/transactions/lookup",
        json={"transaction_ids": [b.id, foreign.id, a.id, "not-an-id", a.id]},
    )
    assert res.status_code == 200
    out = res.json()
    assert [r["id"] for r in out["items"]] == [b.id, a.id]  # order asked, deleted rows included
    assert out["missing"] == [foreign.id, "not-an-id"]  # foreign and unknown look the same
    too_many = await client.post("/api/agent/transactions/lookup", json={"transaction_ids": ["x"] * 101})
    assert too_many.status_code == 422


# --------------------------------------------------------------------------- undo


async def snapshot_rows(db, uid):
    rows = (
        await db.execute(
            text(
                "SELECT id, category_id, category_source, category_confidence, notes, notes_source, merchant "
                "FROM transactions WHERE user_id = :u ORDER BY id"
            ),
            {"u": uid},
        )
    ).all()
    return [tuple(r) for r in rows]


async def test_categorize_undo_restores_category_and_source_exactly(db, agent_client):
    client = await agent_client("write")
    uid = client.user.id
    acct = await helpers.account(db, uid)
    old, new = await helpers.category(db, uid, "Old"), await helpers.category(db, uid, "New")
    a = await helpers.txn(db, uid, acct, "-1.00", category_id=old.id, category_source="rule", merchant="A")
    b = await helpers.txn(db, uid, acct, "-2.00", merchant="B")  # no category at all
    c = await helpers.txn(db, uid, acct, "-3.00", category_id=new.id, category_source="user", merchant="C")
    before = await snapshot_rows(db, uid)

    res = await client.post(
        "/api/agent/transactions/categorize",
        json={"transaction_ids": [a.id, b.id, c.id], "category_id": new.id},
    )
    body = res.json()
    assert res.status_code == 200 and body["updated"] == 2 and body["unchanged"] == 1
    token = body["undo_token"]
    assert token.startswith("undo_")
    await db.refresh(b)
    assert b.category_source == "agent"

    undone = await client.post("/api/agent/undo", json={"token": token})
    assert undone.status_code == 200, undone.text
    out = undone.json()
    assert out["restored"] == 2 and out["refused"] == 0
    assert {r["id"]: r["status"] for r in out["rows"]} == {a.id: "restored", b.id: "restored"}
    db.expire_all()
    assert await snapshot_rows(db, uid) == before  # category, source (also "none") and confidence exactly
    # single use
    again = await client.post("/api/agent/undo", json={"token": token})
    assert again.status_code == 409
    # audited
    n = (
        await db.execute(text("SELECT count(*) FROM audit_log WHERE action = 'transaction.undo'"))
    ).scalar_one()
    assert n == 2


async def test_undo_refuses_rows_changed_since_and_reports_each(db, agent_client):
    client = await agent_client("write")
    uid = client.user.id
    acct = await helpers.account(db, uid)
    cat, other = await helpers.category(db, uid, "Cat"), await helpers.category(db, uid, "Other")
    a = await helpers.txn(db, uid, acct, "-1.00")
    b = await helpers.txn(db, uid, acct, "-2.00")
    token = (
        await client.post(
            "/api/agent/transactions/categorize",
            json={"transaction_ids": [a.id, b.id], "category_id": cat.id},
        )
    ).json()["undo_token"]
    a_id, b_id, other_id = a.id, b.id, other.id
    await db.refresh(a)
    a.category_id, a.category_source = other_id, "user"  # the user re-files one row meanwhile
    await db.flush()
    out = (await client.post("/api/agent/undo", json={"token": token})).json()
    assert out["restored"] == 1 and out["refused"] == 1
    status = {r["id"]: r for r in out["rows"]}
    assert status[a_id]["status"] == "changed_since" and "category_id" in status[a_id]["fields"]
    assert status[b_id]["status"] == "restored"
    db.expire_all()
    assert (await helpers_row(db, a_id)).category_id == other_id  # the user's choice stands
    assert (await helpers_row(db, b_id)).category_id is None


async def helpers_row(db, tid):
    from app.models.ledger import Transaction

    return (await db.execute(select(Transaction).where(Transaction.id == tid))).scalar_one()


async def test_undo_token_expires_and_is_scoped_to_its_user(db, agent_client):
    client = await agent_client("write")
    stranger = await agent_client("write")
    uid = client.user.id
    acct = await helpers.account(db, uid)
    cat = await helpers.category(db, uid)
    row = await helpers.txn(db, uid, acct, "-1.00")
    token = (
        await client.post(
            "/api/agent/transactions/categorize", json={"transaction_ids": [row.id], "category_id": cat.id}
        )
    ).json()["undo_token"]
    assert (await stranger.post("/api/agent/undo", json={"token": token})).status_code == 404
    assert (await client.post("/api/agent/undo", json={"token": "undo_" + "0" * 32})).status_code == 404
    stored = (await db.execute(select(AgentUndo))).scalar_one()
    assert token not in stored.token_hash and len(stored.token_hash) == 64  # only the hash is stored
    stored.expires_at = stored.created_at - dt.timedelta(seconds=1)
    await db.flush()
    res = await client.post("/api/agent/undo", json={"token": token})
    assert res.status_code == 409 and "expired" in res.json()["detail"]


async def test_read_key_cannot_undo(agent_client):
    reader = await agent_client("read")
    assert (await reader.post("/api/agent/undo", json={"token": "undo_" + "0" * 32})).status_code == 403


async def test_patch_undo_restores_category_notes_and_merchant_and_drops_the_rule(db, agent_client):
    client = await agent_client("write")
    uid = client.user.id
    acct = await helpers.account(db, uid)
    old, new = await helpers.category(db, uid, "Old"), await helpers.category(db, uid, "New")
    row = await helpers.txn(
        db, uid, acct, "-4.00", merchant="Orig", category_id=old.id, category_source="classifier",
        notes="mine", notes_source="user", merchant_raw="ORIG 1",
    )  # fmt: skip
    before = await snapshot_rows(db, uid)
    res = await client.patch(
        f"/api/agent/transactions/{row.id}",
        json={
            "category_id": new.id,
            "notes": "agent note",
            "merchant": "Renamed",
            "override_user": True,
            "create_rule": True,
        },
    )
    body = res.json()
    assert res.status_code == 200 and body["rule_id"] and body["undo_token"]
    out = (await client.post("/api/agent/undo", json={"token": body["undo_token"]})).json()
    assert out["restored"] == 2 and out["refused"] == 0
    db.expire_all()
    assert await snapshot_rows(db, uid) == before
    rule = (
        await db.execute(select(CategorizationRule).where(CategorizationRule.id == body["rule_id"]))
    ).scalar_one()
    assert rule.enabled is False and rule.disabled_reason == "deleted_by_agent"


async def test_rule_create_update_delete_undo(db, agent_client):
    client = await agent_client("write")
    uid = client.user.id
    cat, other = await helpers.category(db, uid, "A"), await helpers.category(db, uid, "B")
    created = (
        await client.post(
            "/api/agent/rules", json={"pattern": "kiosk", "category_id": cat.id, "priority": 50}
        )
    ).json()
    rid = created["id"]
    assert (await client.post("/api/agent/undo", json={"token": created["undo_token"]})).json()[
        "restored"
    ] == 1
    assert (await client.get("/api/agent/rules")).json()["total"] == 0  # created rule is gone again
    # update then undo
    created2 = (
        await client.post("/api/agent/rules", json={"pattern": "bakery", "category_id": cat.id})
    ).json()
    upd = (
        await client.patch(
            f"/api/agent/rules/{created2['id']}",
            json={"category_id": other.id, "priority": 7, "pattern": "bakery 2"},
        )
    ).json()
    assert upd["undo_token"] and upd["priority"] == 7
    (await client.post("/api/agent/undo", json={"token": upd["undo_token"]})).raise_for_status()
    back = next(
        r for r in (await client.get("/api/agent/rules")).json()["items"] if r["id"] == created2["id"]
    )
    assert (back["category_id"], back["priority"], back["pattern"]) == (cat.id, 100, "bakery")
    # delete then undo brings it back, enabled
    deleted = (await client.delete(f"/api/agent/rules/{created2['id']}")).json()
    assert deleted["enabled"] is False
    (await client.post("/api/agent/undo", json={"token": deleted["undo_token"]})).raise_for_status()
    back = next(
        r for r in (await client.get("/api/agent/rules")).json()["items"] if r["id"] == created2["id"]
    )
    assert back["enabled"] is True and back["disabled_reason"] is None
    assert rid != created2["id"]


async def test_a_replayed_write_returns_the_same_undo_token_and_records_one_undo(db, agent_client):
    client = await agent_client("write")
    uid = client.user.id
    acct = await helpers.account(db, uid)
    cat = await helpers.category(db, uid)
    row = await helpers.txn(db, uid, acct, "-1.00")
    headers = {"Idempotency-Key": "undo-replay"}
    body = {"transaction_ids": [row.id], "category_id": cat.id}
    first = (await client.post("/api/agent/transactions/categorize", json=body, headers=headers)).json()
    second = (await client.post("/api/agent/transactions/categorize", json=body, headers=headers)).json()
    assert first["undo_token"] == second["undo_token"]
    assert (await db.execute(select(func.count()).select_from(AgentUndo))).scalar_one() == 1


async def test_a_call_that_changes_nothing_gives_no_token(db, agent_client):
    client = await agent_client("write")
    uid = client.user.id
    acct = await helpers.account(db, uid)
    cat = await helpers.category(db, uid)
    row = await helpers.txn(db, uid, acct, "-1.00", category_id=cat.id, category_source="agent")
    res = (
        await client.post(
            "/api/agent/transactions/categorize", json={"transaction_ids": [row.id], "category_id": cat.id}
        )
    ).json()
    assert res["updated"] == 0 and res["undo_token"] is None


# --------------------------------------------------------------------------- clearing a category


async def test_clearing_a_category_respects_the_users_choice(db, agent_client):
    client = await agent_client("write")
    uid = client.user.id
    acct = await helpers.account(db, uid)
    cat = await helpers.category(db, uid)
    mine = await helpers.txn(db, uid, acct, "-1.00", category_id=cat.id, category_source="user")
    auto = await helpers.txn(db, uid, acct, "-2.00", category_id=cat.id, category_source="rule")
    mine_id, cat_id, auto_id = mine.id, cat.id, auto.id

    refused = await client.patch(f"/api/agent/transactions/{mine.id}", json={"category_id": None})
    assert refused.status_code == 409
    refused_bulk = await client.post(
        "/api/agent/transactions/categorize",
        json={"transaction_ids": [mine.id, auto.id], "category_id": None},
    )
    assert refused_bulk.status_code == 409
    ok = await client.patch(f"/api/agent/transactions/{auto.id}", json={"category_id": None})
    assert ok.status_code == 200 and ok.json()["transaction"]["category_id"] is None
    await db.refresh(auto)
    assert auto.category_source is None
    # the user's row can be cleared with override_user, and undone to exactly "user"
    forced = await client.post(
        "/api/agent/transactions/categorize",
        json={"transaction_ids": [mine.id], "category_id": None, "override_user": True},
    )
    assert (
        forced.status_code == 200 and forced.json()["updated"] == 1 and forced.json()["category_id"] is None
    )
    (await client.post("/api/agent/undo", json={"token": forced.json()["undo_token"]})).raise_for_status()
    db.expire_all()
    row = await helpers_row(db, mine_id)
    assert (row.category_id, row.category_source) == (cat_id, "user")
    # an empty update is still refused, and a rule needs a category
    assert (await client.patch(f"/api/agent/transactions/{auto_id}", json={})).status_code == 422
    assert (
        await client.patch(
            f"/api/agent/transactions/{auto_id}", json={"category_id": None, "create_rule": True}
        )
    ).status_code == 422


# --------------------------------------------------------------------------- review by id


async def test_review_item_by_id_is_scoped_to_its_user(db, agent_client):
    client = await agent_client("read")
    stranger = await agent_client("read")
    uid = client.user.id
    acct = await helpers.account(db, uid)
    row = await helpers.txn(db, uid, acct, "-1.00", needs_review=True, review_reason="possible_duplicate")
    await db.flush()
    item = await client.get(f"/api/agent/review/{row.id}")
    assert item.status_code == 200
    body = item.json()
    assert body["id"] == row.id and body["kind"] == "transaction" and body["currency"] == "CHF"
    listed = next(i for i in (await client.get("/api/agent/review")).json()["items"] if i["id"] == row.id)
    assert listed == body  # the same item the queue lists
    assert (await stranger.get(f"/api/agent/review/{row.id}")).status_code == 404
    assert (await client.get("/api/agent/review/00000000-0000-4000-8000-000000000009")).status_code == 404
    assert (await client.get("/api/agent/review/not-an-id")).status_code == 404


# --------------------------------------------------------------------------- dry-run preview

TABLES_ALL = """
SELECT table_name FROM information_schema.tables
WHERE table_schema = 'public' AND table_type = 'BASE TABLE' AND table_name <> 'alembic_version'
ORDER BY 1
"""


async def dump_database(db) -> dict[str, list[str]]:
    """Every row of every table as text, ordered: two equal dumps are the same database."""
    names = [r[0] for r in (await db.execute(text(TABLES_ALL))).all()]
    out = {}
    for name in names:
        # an agent key's last-use stamp is written by authentication itself, not by the request
        source = (
            "(SELECT id, user_id, name, prefix, key_hash, scope, revoked_at, expires_at FROM agent_keys)"
            if name == "agent_keys"
            else f'"{name}"'
        )
        rows = (await db.execute(text(f"SELECT t::text FROM {source} t ORDER BY 1"))).all()
        out[name] = [r[0] for r in rows]
    return out


async def test_preview_runs_the_pipeline_and_leaves_the_database_byte_identical(db, agent_client):
    client = await agent_client("write")
    uid = client.user.id
    acct = await helpers.account(db, uid, "Giro")
    # a pending row the statement line will merge into, a known row for the duplicate, a rule to hit
    cat = await helpers.category(db, uid, "Food")
    db.add(
        CategorizationRule(
            user_id=uid, match_field="description", match_type="contains", pattern="bakery",
            category_id=cat.id, created_by="user",
        )
    )  # fmt: skip
    await helpers.txn(
        db, uid, acct, "-12.30", status="pending", source="live", date=D(2026, 3, 10), merchant="Bakery"
    )
    await db.flush()
    acct_id = acct.id
    data = camt(
        [
            entry("2026-03-10", "-12.30", "Bakery", ref="R1"),
            entry("2026-03-11", "-5.00", "Kiosk", ref="R2"),
        ],
        start="2026-03-01",
        end="2026-03-31",
        opening=None,
    )
    before = await dump_database(db)
    res = await client.post("/api/agent/imports/preview", files=upload(data), data={"account_id": acct_id})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["dry_run"] is True and body["duplicate_file"] is False and body["recognized"] is True
    (st,) = body["statements"]
    assert st["ok"] is True and st["rows_total"] == 2
    assert st["would_add"] == 1 and st["would_merge_into_pending"] == 1 and st["would_skip_duplicate"] == 0
    assert st["account_id"] == acct_id and st["would_create_account"] is False
    assert await dump_database(db) == before  # not one byte differs: batches, rows, rules, audit, locks

    # the real import then does exactly what the preview said
    real = (await client.post("/api/agent/imports", files=upload(data), data={"account_id": acct_id})).json()
    (rs,) = real["statements"]
    assert (rs["rows_inserted"], rs["rows_merged"], rs["rows_duplicate"]) == (1, 1, 0)
    # and previewing the imported file again reports it as a duplicate, again changing nothing
    after_import = await dump_database(db)
    again = (
        await client.post("/api/agent/imports/preview", files=upload(data), data={"account_id": acct_id})
    ).json()
    assert again["duplicate_file"] is True and again["statements"][0]["would_skip_duplicate"] == 2
    assert await dump_database(db) == after_import


async def test_preview_of_a_file_that_creates_its_account_and_of_a_bad_statement(db, agent_client):
    client = await agent_client("write")
    good = camt(
        [entry("2026-03-10", "-1.00", "A", ref="R1")], start="2026-03-01", end="2026-03-31", opening=None
    )
    before = await dump_database(db)
    body = (await client.post("/api/agent/imports/preview", files=upload(good))).json()
    (st,) = body["statements"]
    assert st["would_create_account"] is True and st["account_id"] is None and st["would_add"] == 1
    assert await dump_database(db) == before  # the account it would create does not exist afterwards
    # a statement whose own balances do not add up is reported as refused, still without writing
    bad = camt(
        [entry("2026-03-10", "-1.00", "A", ref="R1")],
        start="2026-03-01",
        end="2026-03-31",
        opening="100.00",
        closing="50.00",
    )
    bad_body = (await client.post("/api/agent/imports/preview", files=upload(bad))).json()
    assert bad_body["statements"][0]["ok"] is False and bad_body["statements"][0]["error"]
    assert await dump_database(db) == before
    # garbage is a 400 like a real import
    assert (await client.post("/api/agent/imports/preview", files=upload(b"%%%"))).status_code == 400
    assert (await db.execute(select(func.count()).select_from(ImportBatch))).scalar_one() == 0


async def test_preview_does_not_run_ai_or_request_jobs(db, agent_client, monkeypatch):
    from app.ingest import categorize_step
    from app.jobs import classifier_train

    async def boom(*_a, **_k):
        raise AssertionError("a preview must not reach this")

    monkeypatch.setattr(categorize_step, "run_ai", boom)
    monkeypatch.setattr(classifier_train, "request_training", boom)
    client = await agent_client("write")
    data = camt(
        [entry("2026-03-10", "-1.00", "A", ref="R9")], start="2026-03-01", end="2026-03-31", opening=None
    )
    assert (await client.post("/api/agent/imports/preview", files=upload(data))).status_code == 200


async def test_the_generated_reference_describes_the_new_routes(agent_client):
    client = await agent_client("read")
    doc = (await client.get("/api/agent/docs")).json()
    routes = {(r["method"], r["path"]): r["scope"] for r in doc["routes"]}
    assert routes[("GET", "/api/agent/overview")] == "read"
    assert routes[("POST", "/api/agent/undo")] == "write"
    assert routes[("POST", "/api/agent/imports/preview")] == "write"
    assert routes[("POST", "/api/agent/transactions/lookup")] == "read"
    assert routes[("GET", "/api/agent/review/{item_id}")] == "read"
    assert routes[("GET", "/api/agent/cards")] == "read"
    assert {"undo", "preview"} <= set(doc["semantics"]["writes"]) and "overview" in doc["semantics"]
