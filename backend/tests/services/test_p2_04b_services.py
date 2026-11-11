"""P2-04b: the AI step's conditional write, repeated regex timeouts, and the new review endpoints."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select, update

from app.ingest import reconcile
from app.models.account import Account
from app.models.categorization import CategorizationRule, Category
from app.models.ledger import ImportBatch, Transaction
from app.services import ai_categorize, rules
from tests.ingest.helpers import add_pending, camt, entry, make_account, rows_of, run_import

# --------------------------------------------------------------------------- 6. the AI step writes conditionally

THREE = camt(
    [
        entry("2026-03-07", "-3.00", "Zzzqx Alpha", ref="A1"),
        entry("2026-03-08", "-4.00", "Zzzqx Beta", ref="A2"),
        entry("2026-03-09", "-5.00", "Zzzqx Gamma", ref="A3"),
    ],
    start="2026-03-01",
    end="2026-03-31",
    opening=None,
)


async def _configure_ai(monkeypatch, answer):
    async def fake_config(db_, uid):
        return ai_categorize.AiConfig(True, "custom", "", "m", "https://ai.example.test", "", "")

    monkeypatch.setattr(ai_categorize, "load_ai_config", fake_config)
    monkeypatch.setattr(ai_categorize, "batch_categorize_with_ai", answer)


async def test_rows_that_change_during_the_ai_call_are_not_overwritten(db, user_id, monkeypatch):
    mine = Category(user_id=user_id, name="Mine", type="expense")
    chosen = Category(user_id=user_id, name="Chosen by hand", type="expense")
    db.add_all([mine, chosen])
    await db.flush()

    async def answer(db_, uid, txns, custom_rules=None):
        # while the model "thinks": the user sets a category on one row and deletes another one.
        # Core statements leave the session's copies of the rows as they were (stale), as a
        # concurrent request would.
        by_merchant = {t["merchant"]: t["id"] for t in txns}
        await db_.execute(
            update(Transaction)
            .where(Transaction.id == by_merchant["Zzzqx Alpha"])
            .values(category_id=chosen.id, category_source="user")
        )
        await db_.execute(
            update(Transaction)
            .where(Transaction.id == by_merchant["Zzzqx Beta"])
            .values(status="void", void_reason="deleted_by_user")
        )
        return ([{"id": t["id"], "category_id": mine.id, "confidence": 0.9} for t in txns], [])

    await _configure_ai(monkeypatch, answer)
    await run_import(db, user_id, THREE, use_ai=True)
    account = (await db.execute(select(Account).where(Account.user_id == user_id))).scalar_one()
    rows = {r.merchant: r for r in await rows_of(db, account.id)}
    for row in rows.values():
        await db.refresh(row)
    assert (rows["Zzzqx Alpha"].category_id, rows["Zzzqx Alpha"].category_source) == (chosen.id, "user")
    assert rows["Zzzqx Beta"].status == "void" and rows["Zzzqx Beta"].category_id is None
    assert (rows["Zzzqx Gamma"].category_id, rows["Zzzqx Gamma"].category_source) == (mine.id, "ai")


async def test_the_ai_import_step_never_selects_void_or_protected_rows(db, user_id, monkeypatch):
    from app.ingest import categorize_step

    account = await make_account(db, user_id)
    cat = Category(user_id=user_id, name="Mine", type="expense")
    db.add(cat)
    await db.flush()
    seen: list[str] = []

    async def answer(db_, uid, txns, custom_rules=None):
        seen.extend(t["merchant"] for t in txns)
        return ([{"id": t["id"], "category_id": cat.id, "confidence": 0.9} for t in txns], [])

    await _configure_ai(monkeypatch, answer)

    def booked(merchant, **kw):
        return Transaction(
            user_id=user_id,
            account_id=account.id,
            date=date(2026, 3, 1),
            amount=Decimal("-1"),
            currency="CHF",
            merchant=merchant,
            source="manual",
            **kw,
        )

    rows = [
        booked("Open"),
        booked("Void", status="void", booking_date=None),
        booked("Agent", category_source="agent"),
    ]
    db.add_all(rows)
    await db.flush()
    placed = await categorize_step.run_ai(db, user_id, [r.id for r in rows])
    assert placed == 1 and seen == ["Open"]


async def test_apply_results_guards_void_protected_and_categorized_rows(db, user_id):
    account = await make_account(db, user_id)
    parent = Category(user_id=user_id, name="Food", type="expense")
    db.add(parent)
    await db.flush()
    child = Category(user_id=user_id, name="Bakery", type="expense", parent_id=parent.id)
    other = Category(user_id=user_id, name="Other", type="expense")
    db.add_all([child, other])
    await db.flush()

    def row(merchant, **kw):
        return Transaction(
            user_id=user_id,
            account_id=account.id,
            date=date(2026, 3, 1),
            amount=Decimal("-1"),
            currency="CHF",
            merchant=merchant,
            source="manual",
            **kw,
        )

    void = row("v", status="void", booking_date=None)
    by_user = row("u", category_id=child.id, category_source="user")
    by_agent = row("a", category_id=child.id, category_source="agent")
    by_rule = row("r", category_id=child.id, category_source="rule")
    open_row = row("o")
    db.add_all([void, by_user, by_agent, by_rule, open_row])
    await db.flush()

    def answers(category):
        return [
            {"id": r.id, "category_id": category.id, "confidence": 0.9}
            for r in (void, by_user, by_agent, by_rule, open_row)
        ]

    # the import step: only rows without any category
    changed = await ai_categorize.apply_results(db, user_id, answers(other), only_uncategorized=True)
    assert changed == [open_row.id]
    for r in (void, by_user, by_agent, by_rule):
        assert r.category_id in (None, child.id) and r.category_source != "ai"
    # the manual step may recategorize a rule's category, never a person's, never a void row,
    # and never replaces a subcategory by its own parent
    open_row.category_id = None
    await db.flush()
    changed = await ai_categorize.apply_results(db, user_id, answers(other))
    assert set(changed) == {by_rule.id, open_row.id}
    await db.execute(update(Transaction).where(Transaction.id == by_rule.id).values(category_id=child.id))
    await db.refresh(by_rule)
    wide = [{"id": by_rule.id, "category_id": parent.id, "confidence": 0.9}]
    assert await ai_categorize.apply_results(db, user_id, wide) == []  # not the subcategory's own parent
    assert by_rule.category_id == child.id
    assert void.category_id is None and (by_user.category_id, by_agent.category_id) == (child.id, child.id)


# --------------------------------------------------------------------------- 11. regex rules: repeated timeouts


async def _regex_rule(db, user_id) -> CategorizationRule:
    rule = CategorizationRule(
        user_id=user_id,
        match_field="description",
        match_type="regex",
        pattern="^(a|a)*$",
        set_kind="transfer",
        created_by="user",
    )
    db.add(rule)
    await db.flush()
    return rule


async def test_a_rule_is_disabled_only_after_repeated_timeouts(db, user_id):
    rule = await _regex_rule(db, user_id)
    assert rules.register_timeout(rule, now=0.0) is False
    assert rules.register_timeout(rule, now=1.0) is False
    assert rule.enabled
    assert rules.register_timeout(rule, now=2.0) is True
    assert rule.enabled is False and rule.disabled_reason == "regex_timeout"


async def test_old_timeouts_expire(db, user_id):
    rule = await _regex_rule(db, user_id)
    for moment in (0.0, 1.0):
        rules.register_timeout(rule, now=moment)
    assert rules.register_timeout(rule, now=rules.STRIKE_WINDOW_S + 10) is False  # the first two aged out
    assert rule.enabled


async def test_the_disable_survives_a_rolled_back_savepoint(db, user_id):
    rule = await _regex_rule(db, user_id)
    await db.commit()
    nested = await db.begin_nested()
    rules.disable_slow(rule)
    await db.flush()
    await nested.rollback()  # a failed statement of an import rolls its savepoint back
    await db.refresh(rule)
    assert rule.enabled  # the in-session change was undone ...
    assert await rules.persist_disabled(db) == 1  # ... and is written again
    await db.refresh(rule)
    assert rule.enabled is False and rule.disabled_reason == "regex_timeout"


async def test_a_failed_statement_keeps_the_rule_it_switched_off(db, user_id, monkeypatch):
    from app.core.errors import Invalid
    from app.ingest import categorize_step

    rule = await _regex_rule(db, user_id)
    await db.commit()
    real_run = categorize_step.run

    async def run_and_disable(*args, **kwargs):
        out = await real_run(*args, **kwargs)
        rules.disable_slow(rule)  # the categorizer gave up on the rule during this statement ...
        return out

    async def boom(*args, **kwargs):
        raise Invalid("statement failed after categorization")  # ... and the statement then failed

    monkeypatch.setattr(categorize_step, "run", run_and_disable)
    monkeypatch.setattr(reconcile, "refresh_detailed", boom)
    report = await run_import(
        db,
        user_id,
        camt(
            [entry("2026-03-07", "-3.00", "Shop", ref="A1")],
            start="2026-03-01",
            end="2026-03-31",
            opening=None,
        ),
    )
    assert report.statements[0].status == "failed"
    await db.refresh(rule)
    assert rule.enabled is False and rule.disabled_reason == "regex_timeout"


# --------------------------------------------------------------------------- review endpoints


async def test_restore_endpoint_refuses_a_double_count_and_can_be_confirmed(db, auth_client):
    from app.ingest import expire

    owner = auth_client.user.id
    account = await make_account(db, owner)
    pending = await add_pending(db, owner, account.id, date(2026, 3, 3), "-12.30", merchant="Example Bakery")
    expire.void_not_in_statement(pending)
    db.add(
        Transaction(
            user_id=owner,
            account_id=account.id,
            status="booked",
            date=date(2026, 3, 5),
            booking_date=date(2026, 3, 5),
            amount=Decimal("-12.30"),
            currency="CHF",
            description="Example Bakery Zurich",
            merchant="Example Bakery",
            source="valiant_camt053",
        )
    )
    await db.flush()
    url = f"/api/review/transactions/{pending.id}/restore"
    refused = await auth_client.post(url)
    assert refused.status_code == 409 and "count it twice" in refused.json()["detail"]
    ok = await auth_client.post(url, json={"confirm_duplicate": True})
    assert ok.status_code == 200 and ok.json()["status"] == "pending"


async def test_dismiss_and_accept_difference_endpoints(db, auth_client):
    from app.services import transaction_service

    owner = auth_client.user.id
    jan = camt(
        [
            entry("2026-01-05", "-10.00", "Shop A", ref="J1"),
            entry("2026-01-06", "-20.00", "Shop B", ref="J2"),
        ],
        start="2026-01-01",
        end="2026-01-31",
        opening="500.00",
        stmt_id="S1",
    )
    feb = camt(
        [entry("2026-02-05", "-30.00", "Shop C", ref="F1")],
        start="2026-02-01",
        end="2026-02-28",
        opening="470.00",
        stmt_id="S2",
    )
    await run_import(db, owner, jan, "jan.xml")
    await run_import(db, owner, feb, "feb.xml")
    account = (await db.execute(select(Account).where(Account.user_id == owner))).scalar_one()
    row = next(r for r in await rows_of(db, account.id) if r.external_ref == "J2")
    await transaction_service.delete_transaction(db, owner, row.id)
    batch = (
        (
            await db.execute(
                select(ImportBatch).where(ImportBatch.user_id == owner).order_by(ImportBatch.period_end)
            )
        )
        .scalars()
        .first()
    )
    assert batch is not None
    queue = (await auth_client.get("/api/review")).json()
    item = next(i for i in queue["items"] if i["id"] == batch.id)
    assert item["actions"] == ["accept_difference"] and float(item["difference"]) == -20.0
    bad = await auth_client.post(f"/api/review/batches/{batch.id}/accept-difference", json={"reason": ""})
    assert bad.status_code == 400
    done = await auth_client.post(
        f"/api/review/batches/{batch.id}/accept-difference", json={"reason": "fee", "amount": "-20.00"}
    )
    assert done.status_code == 200 and done.json()["reconciliation"] == "balanced"
    assert done.json()["adjustment"] == "-20.00"
    listing = (await auth_client.get("/api/imports")).json()
    assert any(
        b["adjustment_amount"] is not None
        and float(b["adjustment_amount"]) == -20.0
        and b["adjustment_reason"] == "fee"
        for b in listing
    )
    nothing = await auth_client.post(f"/api/review/transactions/{row.id}/dismiss")
    assert nothing.status_code == 400
    foreign = await auth_client.post("/api/review/transactions/00000000-0000-4000-8000-0000000000aa/dismiss")
    assert foreign.status_code == 404
