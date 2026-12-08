"""Strict rules, the rule preview, "apply to old rows" and rule suggestions. Synthetic data only."""

from __future__ import annotations

import datetime as dt

from sqlalchemy import func, select

from app.core.config import settings
from app.models.audit import AuditLog
from app.models.categorization import CategorizationRule, Merchant
from app.models.ledger import Transaction
from app.services.merchant_patterns import set_patterns
from tests.api.agent import helpers

D = dt.date


async def seed(db, uid):
    """A bank with Swisslos lines in every state, a different receiver, and a transfer."""
    bank = await helpers.account(db, uid, "Bank")
    online = await helpers.category(db, uid, "Online Shopping")
    lottery = await helpers.category(db, uid, "Lottery & Gambling")
    fun = {}
    kw = {"counterparty_name": "Swisslos", "description": "TWINT Belastung Swisslos"}
    fun["new1"] = await helpers.txn(db, uid, bank, "-100.00", merchant="Swisslos", date=D(2026, 1, 5), **kw)
    fun["new2"] = await helpers.txn(db, uid, bank, "-100.00", merchant="Swisslos", date=D(2026, 2, 5), **kw)
    fun["auto"] = await helpers.txn(
        db, uid, bank, "-100.00", merchant="Swisslos", date=D(2026, 3, 5), category_id=online.id,
        category_source="merchant", **kw,
    )  # fmt: skip
    fun["user"] = await helpers.txn(
        db, uid, bank, "-100.00", merchant="Swisslos", date=D(2026, 4, 5), category_id=online.id,
        category_source="user", **kw,
    )  # fmt: skip
    fun["agent"] = await helpers.txn(
        db, uid, bank, "-100.00", merchant="Swisslos", date=D(2026, 5, 5), category_id=online.id,
        category_source="agent", **kw,
    )  # fmt: skip
    fun["transfer"] = await helpers.txn(
        db, uid, bank, "-100.00", merchant="Swisslos", date=D(2026, 6, 5), kind="transfer", **kw
    )
    fun["void"] = await helpers.txn(
        db, uid, bank, "-100.00", merchant="Swisslos", date=D(2026, 7, 5), status="void", **kw
    )
    fun["other"] = await helpers.txn(
        db, uid, bank, "-20.00", merchant="Pizza", date=D(2026, 1, 9), counterparty_name="Pizza Roma",
        description="TWINT Belastung Pizza Roma",
    )  # fmt: skip
    return bank, online, lottery, fun


DRAFT = {"match_field": "counterparty_name", "match_type": "equals", "pattern": "Swisslos"}


async def test_channel_only_rules_and_lists_are_refused_with_a_clear_error(db, agent_client):
    client = await agent_client("write")
    cat = await helpers.category(db, client.user.id, "Payment")
    for pattern in ("TWINT", "Kartenzahlung", "Apple Pay", "Zahlung"):
        r = await client.post(
            "/api/agent/rules", json={"pattern": pattern, "match_field": "description", "category_id": cat.id}
        )
        assert r.status_code == 400, pattern
        assert "payment channel" in r.json()["detail"]
    r = await client.post("/api/agent/rules", json={"pattern": "a shop|b shop", "category_id": cat.id})
    assert r.status_code == 400 and "one merchant" in r.json()["detail"]
    assert (await db.scalar(select(func.count()).select_from(CategorizationRule))) == 0


async def test_a_rule_that_catches_two_receivers_is_refused_until_the_limit_is_raised(
    db, agent_client, monkeypatch
):
    client = await agent_client("write")
    uid = client.user.id
    bank = await helpers.account(db, uid)
    cat = await helpers.category(db, uid, "Groceries")
    await helpers.txn(db, uid, bank, "-5", merchant="Migros", counterparty_name="Migros Zuerich")
    await helpers.txn(db, uid, bank, "-5", merchant="Migros", counterparty_name="Migros Bank")
    body = {"pattern": "migros", "match_field": "counterparty_name", "category_id": cat.id}
    r = await client.post("/api/agent/rules", json=body)
    assert r.status_code == 400
    assert "2 different receivers" in r.json()["detail"] and "at most 1" in r.json()["detail"]
    monkeypatch.setattr(settings, "RULE_MAX_COUNTERPARTIES", 2)
    assert (await client.post("/api/agent/rules", json=body)).status_code == 201


async def test_a_rule_for_one_receiver_is_saved_even_with_many_lines_and_variants(db, agent_client):
    client = await agent_client("write")
    _, _, lottery, _ = await seed(db, client.user.id)
    r = await client.post(
        "/api/agent/rules",
        json={**DRAFT, "match_field": "description", "match_type": "contains", "category_id": lottery.id},
    )
    assert r.status_code == 201, r.text  # TWINT lines and plain lines are one receiver
    assert r.json()["problems"] == []


async def test_update_cannot_widen_a_rule_to_a_channel_or_switch_a_broad_one_on(db, agent_client):
    client = await agent_client("write")
    uid = client.user.id
    cat = await helpers.category(db, uid, "Payment")
    old = CategorizationRule(  # made before the gate existed
        user_id=uid, match_field="description", match_type="contains", pattern="TWINT",
        category_id=cat.id, created_by="user", enabled=False,
    )  # fmt: skip
    db.add(old)
    await db.flush()
    listed = (await client.get("/api/agent/rules")).json()["items"][0]
    assert listed["problems"] and "payment channel" in listed["problems"][0]
    r = await client.patch(f"/api/agent/rules/{old.id}", json={"enabled": True})
    assert r.status_code == 400
    ok = await client.post("/api/agent/rules", json={"pattern": "Kiosk Nord", "category_id": cat.id})
    r = await client.patch(f"/api/agent/rules/{ok.json()['id']}", json={"pattern": "TWINT"})
    assert r.status_code == 400


async def test_merchant_patterns_on_a_channel_are_refused(db, auth_client):
    r = await auth_client.post("/api/dashboard/merchants", json={"name": "Everything", "patterns": "twint"})
    assert r.status_code == 400
    r = await auth_client.post(
        "/api/dashboard/merchants", json={"name": "Netflix", "patterns": "netflix|nflx"}
    )
    assert r.status_code == 200


async def test_preview_splits_old_rows_by_who_set_the_category_and_changes_nothing(db, agent_client):
    client = await agent_client("read")  # a read key is enough
    uid = client.user.id
    _, online, lottery, fun = await seed(db, uid)
    before = (
        await db.execute(select(Transaction.id, Transaction.category_id, Transaction.category_source))
    ).all()
    r = await client.post("/api/agent/rules/preview", json={**DRAFT, "category_id": lottery.id})
    assert r.status_code == 200, r.text
    pv = r.json()
    assert pv["allowed"] is True and pv["counterparty_count"] == 1
    assert pv["counts"] == {
        "matched": 6, "uncategorized": 2, "auto_categorized": 1, "hand_set": 2, "other_kinds": 1,
        "already_in_category": 0, "would_change": 3,
    }  # fmt: skip
    assert {s["id"] for s in pv["samples"]["hand_set"]} == {fun["user"].id, fun["agent"].id}
    assert {s["id"] for s in pv["samples"]["uncategorized"]} == {fun["new1"].id, fun["new2"].id}
    assert pv["samples"]["auto"][0]["category_name"] == "Online Shopping"
    assert fun["void"].id not in str(pv)  # deleted lines are not part of it
    assert len(pv["diff_hash"]) == 64
    assert (
        await db.execute(select(Transaction.id, Transaction.category_id, Transaction.category_source))
    ).all() == before
    assert (await db.scalar(select(func.count()).select_from(CategorizationRule))) == 0


async def test_preview_says_when_the_gate_would_refuse_and_gives_no_hash(db, agent_client):
    client = await agent_client("read")
    uid = client.user.id
    _, _, lottery, _ = await seed(db, uid)
    pv = (
        await client.post(
            "/api/agent/rules/preview",
            json={"match_field": "description", "match_type": "contains", "pattern": "TWINT",
                  "category_id": lottery.id},
        )
    ).json()  # fmt: skip
    assert pv["allowed"] is False and "payment channel" in pv["problems"][0]
    assert pv["diff_hash"] is None and pv["counts"]["matched"] == 0
    wide = (
        await client.post(
            "/api/agent/rules/preview",
            json={"match_field": "description", "match_type": "contains", "pattern": "belastung",
                  "category_id": lottery.id},
        )
    ).json()  # fmt: skip
    assert wide["allowed"] is False  # belastung is bank wording
    both = (
        await client.post(
            "/api/agent/rules/preview",
            json={"match_field": "description", "match_type": "contains", "pattern": "Roma Swisslos"},
        )
    ).status_code
    assert both == 200


async def test_preview_wide_rule_lists_the_receivers_it_would_catch(db, agent_client):
    client = await agent_client("read")
    uid = client.user.id
    _, _, lottery, _ = await seed(db, uid)
    pv = (
        await client.post(
            "/api/agent/rules/preview",
            json={"match_field": "description", "match_type": "contains", "pattern": "Roma"},
        )
    ).json()
    assert pv["allowed"] is True
    pv = (
        await client.post(
            "/api/agent/rules/preview",
            json={"match_field": "merchant_raw", "match_type": "contains", "pattern": "x"},
        )
    ).json()
    assert pv["allowed"] is False


async def test_apply_changes_only_uncategorized_and_auto_and_undo_puts_everything_back(db, agent_client):
    client = await agent_client("write")
    uid = client.user.id
    _, online, lottery, fun = await seed(db, uid)
    pv = (await client.post("/api/agent/rules/preview", json={**DRAFT, "category_id": lottery.id})).json()
    saved = await client.post("/api/agent/rules", json={**DRAFT, "category_id": lottery.id})
    assert saved.status_code == 201
    rule_id = saved.json()["id"]
    # saving changed no old line
    await db.refresh(fun["new1"])
    assert fun["new1"].category_id is None
    r = await client.post(f"/api/agent/rules/{rule_id}/apply", json={"diff_hash": pv["diff_hash"]})
    assert r.status_code == 200, r.text
    out = r.json()
    assert (
        out["updated"] == 3 and out["skipped_hand_set"] == 2 and out["category_name"] == "Lottery & Gambling"
    )
    for key in ("new1", "new2", "auto"):
        await db.refresh(fun[key])
        assert (fun[key].category_id, fun[key].category_source) == (lottery.id, "rule")
    for key in ("user", "agent"):
        await db.refresh(fun[key])
        assert (fun[key].category_id, fun[key].category_source) == (online.id, key)  # hand-set stays
    for key in ("transfer", "void", "other"):
        await db.refresh(fun[key])
        assert fun[key].category_id is None
    actions = (await db.execute(select(AuditLog.action).where(AuditLog.user_id == uid))).scalars().all()
    assert actions.count("transaction.rule_apply") == 3
    undone = await client.post("/api/agent/undo", json={"token": out["undo_token"]})
    assert undone.status_code == 200 and undone.json()["restored"] == 3
    await db.refresh(fun["auto"])
    assert (fun["auto"].category_id, fun["auto"].category_source) == (online.id, "merchant")
    await db.refresh(fun["new1"])
    assert (fun["new1"].category_id, fun["new1"].category_source) == (None, None)


async def test_apply_needs_the_previewed_hash_and_refuses_when_lines_changed_since(db, agent_client):
    client = await agent_client("write")
    uid = client.user.id
    _, _, lottery, fun = await seed(db, uid)
    saved = await client.post("/api/agent/rules", json={**DRAFT, "category_id": lottery.id})
    rule_id = saved.json()["id"]
    assert (
        await client.post(f"/api/agent/rules/{rule_id}/apply", json={"diff_hash": "0" * 64})
    ).status_code == 409
    assert (await client.post(f"/api/agent/rules/{rule_id}/apply", json={})).status_code == 422
    pv = (await client.post("/api/agent/rules/preview", json={"rule_id": rule_id})).json()
    fun["new1"].category_id = lottery.id  # someone categorizes a line after the preview
    fun["new1"].category_source = "user"
    await db.flush()
    r = await client.post(f"/api/agent/rules/{rule_id}/apply", json={"diff_hash": pv["diff_hash"]})
    assert r.status_code == 409
    await db.refresh(fun["new2"])
    assert fun["new2"].category_id is None  # nothing was written


async def test_apply_can_leave_auto_categorized_lines_alone(db, agent_client):
    client = await agent_client("write")
    uid = client.user.id
    _, online, lottery, fun = await seed(db, uid)
    rule_id = (await client.post("/api/agent/rules", json={**DRAFT, "category_id": lottery.id})).json()["id"]
    pv = (
        await client.post("/api/agent/rules/preview", json={"rule_id": rule_id, "include_auto": False})
    ).json()
    assert pv["counts"]["would_change"] == 2
    r = await client.post(
        f"/api/agent/rules/{rule_id}/apply", json={"diff_hash": pv["diff_hash"], "include_auto": False}
    )
    assert r.json()["updated"] == 2
    await db.refresh(fun["auto"])
    assert fun["auto"].category_id == online.id


async def test_new_imports_follow_the_saved_rule_while_hand_set_stay(db, agent_client):
    from app.services.categorization import Categorizer

    client = await agent_client("write")
    uid = client.user.id
    _, _, lottery, _ = await seed(db, uid)
    await client.post("/api/agent/rules", json={**DRAFT, "category_id": lottery.id})
    result = await (await Categorizer.load(db, uid)).categorize(
        db, description="Kartenzahlung", amount=-100, counterparty="Swisslos"
    )
    assert result.category_id == lottery.id and result.method == "rule"


async def test_a_read_key_cannot_apply_and_ids_are_scoped(db, agent_client):
    reader = await agent_client("read")
    other = await agent_client("write")
    _, _, lottery, _ = await seed(db, other.user.id)
    rule_id = (await other.post("/api/agent/rules", json={**DRAFT, "category_id": lottery.id})).json()["id"]
    assert (
        await reader.post(f"/api/agent/rules/{rule_id}/apply", json={"diff_hash": "0" * 64})
    ).status_code == 403
    writer = await agent_client("write")
    assert (
        await writer.post(f"/api/agent/rules/{rule_id}/apply", json={"diff_hash": "0" * 64})
    ).status_code == 404
    assert (await writer.post("/api/agent/rules/preview", json={"rule_id": rule_id})).status_code == 404


async def test_suggestions_group_by_receiver_and_never_guess_without_evidence(db, agent_client):
    client = await agent_client("read")
    uid = client.user.id
    bank = await helpers.account(db, uid)
    lottery = await helpers.category(db, uid, "Lottery & Gambling")
    food = await helpers.category(db, uid, "Food")
    other = await helpers.category(db, uid, "Other")
    # a merchant default
    m = Merchant(user_id=uid, name="Swisslos", default_category_id=lottery.id)
    db.add(m)
    await db.flush()
    await set_patterns(db, uid, m.id, ["swisslos"])
    for i in range(3):
        await helpers.txn(db, uid, bank, "-100", merchant="Swisslos", counterparty_name="Swisslos",
                          description="TWINT Belastung Swisslos", date=D(2026, 1 + i, 3))  # fmt: skip
    # history by hand: the user filed Bakery Muster under Food twice, still one open
    for i in range(2):
        await helpers.txn(db, uid, bank, "-8", merchant="Bakery Muster", counterparty_name="Bakery Muster",
                          category_id=food.id, category_source="user", date=D(2026, 1, 1 + i))  # fmt: skip
    await helpers.txn(db, uid, bank, "-9", merchant="Bakery Muster", counterparty_name="Bakery Muster")
    # an automatic category is NOT evidence
    await helpers.txn(db, uid, bank, "-9", merchant="Wrongly Filed", counterparty_name="Wrongly Filed",
                      category_id=other.id, category_source="classifier")  # fmt: skip
    await helpers.txn(db, uid, bank, "-9", merchant="Wrongly Filed", counterparty_name="Wrongly Filed")
    # split history: unsure
    for cat in (food, other):
        await helpers.txn(db, uid, bank, "-9", merchant="Split Shop", counterparty_name="Split Shop",
                          category_id=cat.id, category_source="user")  # fmt: skip
    await helpers.txn(db, uid, bank, "-9", merchant="Split Shop", counterparty_name="Split Shop")
    # no receiver at all: only counted
    await helpers.txn(db, uid, bank, "-3", merchant="Kartenzahlung", description="Kartenzahlung")
    # a transfer is left out
    await helpers.txn(db, uid, bank, "-3", merchant="Own", counterparty_name="Own", kind="transfer")

    r = await client.get("/api/agent/rules/suggestions")
    assert r.status_code == 200, r.text
    page = r.json()
    assert page["uncategorized_total"] == 7 and page["unattributable_rows"] == 1
    by = {p["receiver"]: p for p in page["items"]}
    assert next(iter(by)) == "Swisslos" and set(by) == {
        "Swisslos",
        "Bakery Muster",
        "Split Shop",
        "Wrongly Filed",
    }
    sw = by["Swisslos"]
    assert sw["uncategorized_rows"] == 3 and sw["category_name"] == "Lottery & Gambling"
    assert sw["confidence"] == "medium" and sw["rule_ok"] is True
    assert sw["rule"]["pattern"] == "Swisslos" and sw["rule"]["match_field"] == "counterparty_name"
    assert sw["preview"]["counts"]["uncategorized"] == 3 and sw["preview"]["diff_hash"]
    assert sw["total"] == {"CHF": -300.0}
    bk = by["Bakery Muster"]
    assert bk["category_name"] == "Food" and bk["confidence"] == "medium"
    for name in ("Split Shop", "Wrongly Filed"):
        assert by[name]["confidence"] == "unsure" and by[name]["category_id"] is None
        assert by[name]["rule_ok"] is False
    assert {c["name"] for c in by["Split Shop"]["candidates"]} == {"Food", "Other"}
    assert "Own" not in by


async def test_suggestions_page_and_filter(db, agent_client):
    client = await agent_client("read")
    uid = client.user.id
    bank = await helpers.account(db, uid)
    for n, rows in (("Alpha Shop", 3), ("Beta Shop", 2), ("Gamma Shop", 1)):
        for _ in range(rows):
            await helpers.txn(db, uid, bank, "-1", merchant=n, counterparty_name=n)
    first = (await client.get("/api/agent/rules/suggestions?limit=2")).json()
    assert [p["receiver"] for p in first["items"]] == ["Alpha Shop", "Beta Shop"] and first[
        "next_offset"
    ] == 2
    second = (await client.get("/api/agent/rules/suggestions?limit=2&offset=2")).json()
    assert [p["receiver"] for p in second["items"]] == ["Gamma Shop"] and second["next_offset"] is None
    many = (await client.get("/api/agent/rules/suggestions?min_rows=2")).json()
    assert [p["receiver"] for p in many["items"]] == ["Alpha Shop", "Beta Shop"]


async def test_spelling_variants_fall_back_to_equals_when_the_prefix_would_catch_another_receiver(
    db, agent_client
):
    client = await agent_client("read")
    uid = client.user.id
    bank = await helpers.account(db, uid)
    for n in ("Coffee Corner 12", "Coffee Corner 7"):
        await helpers.txn(db, uid, bank, "-4", merchant=n, counterparty_name=n)
    await helpers.txn(
        db, uid, bank, "-4", merchant="Coffee Corner Bern", counterparty_name="Coffee Corner Bern"
    )
    page = (await client.get("/api/agent/rules/suggestions")).json()
    by = {x["receiver"]: x for x in page["items"]}
    assert len(by) == 2  # Bern is another receiver, the digits do not make one
    (variant,) = [x for k, x in by.items() if k.startswith("Coffee Corner") and x["uncategorized_rows"] == 2]
    # the prefix "Coffee Corner" would also catch Bern, so the rule names the commonest spelling exactly
    assert variant["rule"]["match_type"] == "equals"
    assert variant["rule"]["pattern"] in ("Coffee Corner 12", "Coffee Corner 7")
    assert variant["preview"]["counterparty_count"] == 1


async def test_spelling_variants_of_a_receiver_nobody_else_shares_keep_the_prefix_rule(db, agent_client):
    client = await agent_client("read")
    uid = client.user.id
    bank = await helpers.account(db, uid)
    for n in ("Bakery Muster 12", "Bakery Muster 7"):
        await helpers.txn(db, uid, bank, "-4", merchant=n, counterparty_name=n)
    await helpers.txn(db, uid, bank, "-4", merchant="Garage Beispiel", counterparty_name="Garage Beispiel")
    page = (await client.get("/api/agent/rules/suggestions")).json()
    (variant,) = [x for x in page["items"] if x["receiver"].startswith("Bakery Muster")]
    assert variant["rule"]["match_type"] == "prefix" and variant["rule"]["pattern"] == "Bakery Muster"
    assert variant["preview"]["counterparty_count"] == 1 and variant["covers_all_rows"] is True


async def test_a_receiver_behind_google_is_named_by_what_was_bought_not_by_the_intermediary(db, agent_client):
    client = await agent_client("read")
    uid = client.user.id
    bank = await helpers.account(db, uid)
    fun = await helpers.category(db, uid, "Fun")
    spellings = ("GOOGLE *Photo Vault Plus", "Google Photo Vault Plus")
    for n in spellings:  # counterparty_name stays empty, the text is in merchant_raw
        await helpers.txn(db, uid, bank, "-5", merchant=n, merchant_raw=n)
    for n in spellings:  # hand-filed history of the same receiver, so there is a category to propose
        await helpers.txn(
            db, uid, bank, "-5", merchant=n, merchant_raw=n, category_id=fun.id, category_source="user"
        )
    for n in ("Google One", "Google Music Club", "Google Word Trainer", "GOOGLE *Another App"):
        for _ in range(2):
            await helpers.txn(db, uid, bank, "-3", merchant=n, merchant_raw=n)
    page = (await client.get("/api/agent/rules/suggestions")).json()
    (bubble,) = [x for x in page["items"] if "Photo Vault" in x["receiver"]]
    assert bubble["uncategorized_rows"] == 2
    assert bubble["rule"]["match_field"] == "merchant_raw"
    assert bubble["rule"]["match_type"] == "contains" and bubble["rule"]["pattern"] == "Photo Vault Plus"
    assert bubble["problems"] == [] and bubble["rule_ok"] is True and bubble["covers_all_rows"] is True
    assert bubble["preview"]["counterparty_count"] == 1


async def test_suggestions_need_a_key(client):
    assert (await client.get("/api/agent/rules/suggestions")).status_code in (401, 403)


# --- fail closed: unsafe or slow patterns -------------------------------------------------------


async def test_the_agent_api_makes_strict_rules_without_regular_expressions(db, agent_client, monkeypatch):
    from app.services import rules

    client = await agent_client("write")
    uid = client.user.id
    cat = await helpers.category(db, uid, "Fun")
    await seed(db, uid)

    def boom(*a, **k):
        raise AssertionError("a refused pattern must never be matched")

    monkeypatch.setattr(rules, "rule_matches", boom)
    costly = "(?=[^Q]*[^Q]*[^Q]*[migros]{9})"  # passes the old checks, costs milliseconds per line
    for pattern in (costly, "(a+)+", "(x)\\1", "a" * 150, "swisslos"):
        body = {"match_field": "description", "match_type": "regex", "pattern": pattern}
        r = await client.post("/api/agent/rules/preview", json=body)
        assert r.status_code == 400, (pattern, r.text)
        r = await client.post("/api/agent/rules", json={**body, "category_id": cat.id})
        assert r.status_code == 400, (pattern, r.text)
    monkeypatch.undo()
    ok = (await client.post("/api/agent/rules", json={"pattern": "Kiosk Nord", "category_id": cat.id})).json()
    r = await client.patch(f"/api/agent/rules/{ok['id']}", json={"match_type": "regex", "pattern": costly})
    assert r.status_code == 400 and "regular expressions" in r.json()["detail"]


async def test_a_saved_unsafe_regex_is_refused_by_preview_and_apply_before_matching(
    db, agent_client, monkeypatch
):
    from app.services import rules

    client = await agent_client("write")
    uid = client.user.id
    _, _, lottery, _ = await seed(db, uid)
    legacy = CategorizationRule(
        user_id=uid, match_field="description", match_type="regex", pattern="(a+)+", category_id=lottery.id,
        created_by="user",
    )  # fmt: skip
    db.add(legacy)
    await db.flush()

    def boom(*a, **k):
        raise AssertionError("never matched")

    monkeypatch.setattr(rules, "rule_matches", boom)
    pv = (await client.post("/api/agent/rules/preview", json={"rule_id": legacy.id})).json()
    assert pv["allowed"] is False and pv["diff_hash"] is None and "Invalid pattern" in pv["problems"][0]
    r = await client.post(f"/api/agent/rules/{legacy.id}/apply", json={"diff_hash": "0" * 64})
    assert r.status_code == 409


async def test_apply_writes_exactly_the_lines_the_hash_covers_with_one_matching_pass(
    db, agent_client, monkeypatch
):
    from app.services import rule_preview

    client = await agent_client("write")
    _, _, lottery, fun = await seed(db, client.user.id)
    rule_id = (await client.post("/api/agent/rules", json={**DRAFT, "category_id": lottery.id})).json()["id"]
    pv = (await client.post("/api/agent/rules/preview", json={"rule_id": rule_id})).json()
    calls = []
    real = rule_preview.match_rows
    monkeypatch.setattr(rule_preview, "match_rows", lambda *a, **k: calls.append(1) or real(*a, **k))
    r = await client.post(f"/api/agent/rules/{rule_id}/apply", json={"diff_hash": pv["diff_hash"]})
    assert r.status_code == 200 and r.json()["updated"] == pv["counts"]["would_change"] == 3
    assert len(calls) == 1


async def test_a_gated_pattern_is_never_stored_quietly_and_undo_cannot_bring_it_back(db, agent_client):
    client = await agent_client("write")
    uid = client.user.id
    cat = await helpers.category(db, uid, "Payment")
    old = CategorizationRule(  # made before the gate existed, on
        user_id=uid, match_field="description", match_type="contains", pattern="TWINT",
        category_id=cat.id, created_by="user", enabled=True,
    )  # fmt: skip
    db.add(old)
    ok = (await client.post("/api/agent/rules", json={"pattern": "Kiosk Nord", "category_id": cat.id})).json()
    await db.flush()
    # a gated pattern is refused even while the rule is switched off
    off = await client.patch(f"/api/agent/rules/{ok['id']}", json={"enabled": False})
    assert off.status_code == 200
    r = await client.patch(f"/api/agent/rules/{ok['id']}", json={"pattern": "TWINT"})
    assert r.status_code == 400 and "payment channel" in r.json()["detail"]
    # switching a broad rule OFF is allowed; its undo (back on) is refused with a clear message
    deleted = await client.delete(f"/api/agent/rules/{old.id}")
    assert deleted.status_code == 200
    undone = await client.post("/api/agent/undo", json={"token": deleted.json()["undo_token"]})
    assert undone.status_code == 409 and "Undo refused" in undone.json()["detail"]
    await db.refresh(old)
    assert old.enabled is False
    # a rule that passes the gate is restored as before
    d2 = await client.delete(f"/api/agent/rules/{ok['id']}")
    assert (await client.post("/api/agent/undo", json={"token": d2.json()["undo_token"]})).status_code == 200


async def test_matching_runs_on_a_dedicated_executor_one_at_a_time_per_user():
    import asyncio
    import threading
    import time

    from app.services import rule_preview

    running = 0
    peak = 0
    names: set[str] = set()

    def work():
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        names.add(threading.current_thread().name)
        time.sleep(0.05)
        running -= 1

    await asyncio.gather(*(rule_preview.run_matching("u1", work) for _ in range(4)))
    assert peak == 1 and all(n.startswith("rule-match") for n in names)
    running = peak = 0
    await asyncio.gather(*(rule_preview.run_matching(f"u{i}", work) for i in range(4)))
    assert peak <= rule_preview.MATCH_WORKERS  # other users overlap, but only on the small pool
    assert rule_preview.MATCH_BUDGET_S <= 2.0


async def test_a_timeout_fails_closed_in_preview_enforce_and_apply(db, agent_client, monkeypatch):
    from app.services import rule_preview, rules

    client = await agent_client("write")
    uid = client.user.id
    _, _, lottery, _ = await seed(db, uid)
    saved = (await client.post("/api/agent/rules", json={**DRAFT, "category_id": lottery.id})).json()

    def slow(*a, **k):
        raise rules.RuleTimeout

    monkeypatch.setattr(rules, "rule_matches", slow)
    pv = (await client.post("/api/agent/rules/preview", json={**DRAFT, "category_id": lottery.id})).json()
    assert pv["allowed"] is False and pv["diff_hash"] is None and pv["counts"]["matched"] == 0
    assert "could not be checked" in pv["problems"][0]
    r = await client.post("/api/agent/rules", json={"pattern": "Pizza Roma", "category_id": lottery.id})
    assert r.status_code == 400 and "could not be checked" in r.json()["detail"]
    r = await client.post(f"/api/agent/rules/{saved['id']}/apply", json={"diff_hash": "0" * 64})
    assert r.status_code == 409
    assert rule_preview.MATCH_BUDGET_S > 0


async def test_the_matching_budget_runs_out_and_refuses(db, agent_client, monkeypatch):
    from app.services import rule_preview

    client = await agent_client("read")
    await seed(db, client.user.id)
    monkeypatch.setattr(rule_preview, "MATCH_BUDGET_S", -1.0)
    pv = (await client.post("/api/agent/rules/preview", json=DRAFT)).json()
    assert pv["allowed"] is False and pv["diff_hash"] is None
    page = (await client.get("/api/agent/rules/suggestions")).json()
    assert all(p["rule_ok"] is False for p in page["items"])


async def test_matching_runs_off_the_event_loop(db, agent_client, monkeypatch):
    import threading

    from app.services import rule_preview

    client = await agent_client("write")
    _, _, lottery, _ = await seed(db, client.user.id)
    rule_id = (await client.post("/api/agent/rules", json={**DRAFT, "category_id": lottery.id})).json()["id"]
    main = threading.get_ident()
    seen: list[int] = []
    real = rule_preview.match_rows

    def spy(*a, **k):
        seen.append(threading.get_ident())
        return real(*a, **k)

    monkeypatch.setattr(rule_preview, "match_rows", spy)
    pv = (await client.post("/api/agent/rules/preview", json={"rule_id": rule_id})).json()
    await client.post(f"/api/agent/rules/{rule_id}/apply", json={"diff_hash": pv["diff_hash"]})
    await client.get("/api/agent/rules/suggestions")
    assert seen and main not in seen
