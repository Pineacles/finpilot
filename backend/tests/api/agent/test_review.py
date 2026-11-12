"""The monthly review, the statement reminders and resolving review items on the agent API.
Synthetic data only; the month under review is a finished one (March 2026)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from app.models.account import Account
from app.models.ledger import CardStatement, ImportBatch, Notification
from app.models.planning import Budget
from app.services import review
from tests.api.agent import helpers

D = dt.date
MARCH = D(2026, 3, 1)
TODAY = D(2026, 4, 15)  # after the month: nothing is "in progress"


async def reviewed(db, uid, month=MARCH, today=TODAY):
    return await review.monthly_review(db, uid, month, today)


async def seed(db, uid):
    """One bank account and one card with a typical March, and the history the comparisons need."""
    bank = await helpers.account(db, uid, "Main", institution="valiant", reconciled_through=D(2026, 2, 28))
    card = await helpers.account(db, uid, "Visa", kind="card", institution="viseca")
    groceries = await helpers.category(db, uid, "Groceries")
    rent = await helpers.category(db, uid, "Rent")
    transfer = await helpers.category(db, uid, "Transfer", "transfer")

    async def t(account, amount, merchant, day, **kw):
        return await helpers.txn(db, uid, account, amount, merchant=merchant, date=day, **kw)

    rows = {}
    rows["coop"] = await t(bank, "-100.00", "Coop", D(2026, 3, 5), category_id=groceries.id)
    rows["migros"] = await t(bank, "-80.00", "Migros", D(2026, 3, 12), category_id=groceries.id)
    rows["rent"] = await t(bank, "-1500.00", "Landlord", D(2026, 3, 1), category_id=rent.id)
    rows["salary"] = await t(bank, "5000.00", "Employer", D(2026, 3, 25))
    # never counted: a card bill payment, a transfer category, an expired row, a deleted row
    rows["settlement"] = await t(bank, "-700.00", "Card bill", D(2026, 3, 20), kind="settlement")
    rows["transfer"] = await t(bank, "-300.00", "Savings", D(2026, 3, 21), category_id=transfer.id)
    rows["expired"] = await t(bank, "-999.00", "Ghost", D(2026, 3, 3), status="void", void_reason="expired")
    rows["deleted"] = await t(
        bank, "-50.00", "Oops", D(2026, 3, 4), status="void", void_reason="deleted_by_user"
    )
    # pending and estimated: counts, marked
    rows["estimated"] = await t(
        card, "-40.00", "Shop Abroad", D(2026, 3, 18), status="pending", amount_estimated=True,
        category_id=groceries.id, source="live",
    )  # fmt: skip
    return {
        "bank": bank,
        "card": card,
        "groceries": groceries,
        "rent": rent,
        "transfer": transfer,
        "rows": rows,
        "t": t,
    }


async def test_monthly_review_excludes_settlements(db, user_id):
    world = await seed(db, user_id)
    result = await reviewed(db, user_id)

    assert result.month == "2026-03" and result.currency == "CHF" and not result.in_progress
    # spending = 100 + 80 + 1500 + 40 (estimated, still counts); the settlement, the transfer category, the
    # expired and the deleted rows count nowhere
    assert result.totals.spending == Decimal("1720.00")
    assert result.totals.income == Decimal("5000.00")
    assert result.totals.net == Decimal("3280.00")
    assert result.totals.estimated_spending == Decimal("40.00")
    assert result.totals.transaction_count == 5
    by_name = {c.name: c for c in result.by_category}
    assert by_name["Groceries"].spent == Decimal("220.00") and by_name["Groceries"].estimated == Decimal(
        "40.00"
    )
    assert by_name["Rent"].spent == Decimal("1500.00")
    assert "Transfer" not in by_name
    assert all(m.merchant != "Card bill" and m.merchant != "Ghost" for m in result.top_merchants)
    assert result.top_merchants[0].merchant == "Landlord"
    ids = {i for m in result.top_merchants for i in m.transaction_ids}
    assert world["rows"]["settlement"].id not in ids and world["rows"]["deleted"].id not in ids


async def test_comparisons_with_last_year_and_the_trailing_average(db, user_id):
    world = await seed(db, user_id)
    t, groceries = world["t"], world["groceries"]
    await t(world["bank"], "-90.00", "Coop", D(2025, 3, 6), category_id=groceries.id)  # same month last year
    for month in (12, 1, 2):  # the three months before March: 150 each
        await t(
            world["bank"],
            "-150.00",
            "Coop",
            D(2025 if month == 12 else 2026, month, 9),
            category_id=groceries.id,
        )

    line = next(c for c in (await reviewed(db, user_id)).by_category if c.name == "Groceries")
    assert line.vs_last_year.baseline == Decimal("90.00") and line.vs_last_year.change == Decimal("130.00")
    assert line.vs_last_year.change_pct == Decimal("144.44")
    assert line.vs_trailing_3m_avg.baseline == Decimal(
        "150.00"
    ) and line.vs_trailing_3m_avg.change == Decimal("70.00")
    assert len(line.vs_trailing_3m_avg.filters) == 3 and len(line.vs_last_year.filters) == 1


async def test_running_month_is_compared_like_with_like(db, user_id):
    world = await seed(db, user_id)
    t, groceries = world["t"], world["groceries"]
    # February: 100 in its first ten days, 500 after; reviewing March while it is day 10
    await t(world["bank"], "-100.00", "Coop", D(2026, 2, 3), category_id=groceries.id)
    await t(world["bank"], "-500.00", "Coop", D(2026, 2, 20), category_id=groceries.id)
    result = await reviewed(db, user_id, today=D(2026, 3, 10))
    assert result.in_progress and result.as_of == D(2026, 3, 10)
    assert result.totals.spending == Decimal("1600.00")  # only what happened by the 10th
    january_to_may = result.totals.spending_vs_trailing_3m_avg
    assert january_to_may.baseline == Decimal("33.33")  # (0 + 100 + 0) / 3: the same ten days of each month


async def test_unusual_transactions_follow_the_documented_rule(db, user_id):
    world = await seed(db, user_id)
    t, groceries, bank = world["t"], world["groceries"], world["bank"]
    for i in range(6):  # the usual grocery shop over the past year: 50 each
        await t(bank, "-50.00", "Coop", D(2025, 6 + i, 3), category_id=groceries.id)
    big = await t(bank, "-300.00", "Coop", D(2026, 3, 28), category_id=groceries.id)
    new = await t(bank, "-250.00", "Luxury Watches", D(2026, 3, 29))
    small_new = await t(bank, "-60.00", "Newsstand", D(2026, 3, 30))  # new merchant but below the floor

    unusual = {u.transaction_id: u for u in (await reviewed(db, user_id)).unusual}
    assert unusual[big.id].rule == "large_for_category" and unusual[big.id].baseline == Decimal("50.00")
    assert unusual[big.id].factor == Decimal("6.00")
    assert unusual[new.id].rule == "new_merchant_large" and unusual[new.id].baseline is None
    assert small_new.id not in unusual
    assert world["rows"]["rent"].id in unusual  # 1500, never seen before: new merchant, large
    assert world["rows"]["settlement"].id not in unusual


async def test_subscriptions_new_missing_and_price_changed(db, user_id):
    world = await seed(db, user_id)
    t, bank = world["t"], world["bank"]
    for day in (D(2025, 12, 5), D(2026, 1, 5), D(2026, 2, 5)):
        await t(bank, "-15.00", "Netflix", day)
        await t(bank, "-40.00", "Gym", day.replace(day=1))
    await t(bank, "-17.00", "Netflix", D(2026, 3, 5))  # the price went up; the Gym did not charge
    for day in (D(2026, 1, 10), D(2026, 2, 10), D(2026, 3, 10)):
        await t(bank, "-10.00", "Spotify", day)  # the third payment makes it a subscription

    subs = (await reviewed(db, user_id)).subscriptions
    assert [s.merchant for s in subs.new] == ["Spotify"]
    assert [s.merchant for s in subs.missing] == ["Gym"] and subs.missing[0].expected_on == D(2026, 3, 1)
    (changed,) = subs.price_changed
    assert (changed.merchant, changed.previous_amount, changed.amount) == (
        "Netflix",
        Decimal("15.00"),
        Decimal("17.00"),
    )
    assert all(s.transaction_ids for s in subs.new + subs.missing + subs.price_changed)


async def test_budgets_cards_bills_and_owed(db, user_id):
    world = await seed(db, user_id)
    db.add(
        Budget(user_id=user_id, name="Food", amount=Decimal("200"), period="monthly", start_date=MARCH,
               category_id=world["groceries"].id)
    )  # fmt: skip
    db.add(Budget(user_id=user_id, name="Yearly", amount=Decimal("9000"), period="yearly", start_date=MARCH))
    db.add(
        CardStatement(
            user_id=user_id, card_account_id=world["card"].id, bill_date=D(2026, 3, 20), amount_due=Decimal("700.00"),
            items_total=Decimal("650.00"), difference=Decimal("50.00"), status="mismatch",
        )
    )  # fmt: skip
    result = await reviewed(db, user_id)
    (food,) = result.budgets  # the yearly budget is not a monthly one
    assert (food.limit, food.spent, food.remaining, food.status) == (
        Decimal("200.00"), Decimal("220.00"), Decimal("0"), "exceeded",
    )  # fmt: skip
    assert food.filter["category_id"] == world["groceries"].id and food.currency == "CHF"
    (owed,) = result.card_owed
    assert (owed.name, owed.owed, owed.owed_pending, owed.owed_confirmed) == (
        "Visa", Decimal("40.00"), Decimal("40.00"), Decimal("0.00"),
    )  # fmt: skip
    (bill,) = result.bill_checks
    assert (bill.status, bill.difference, bill.amount_due, bill.card_name) == ("mismatch", Decimal("50.00"), Decimal("700.00"), "Visa")  # fmt: skip


async def test_silent_live_feed_while_a_statement_shows_activity(db, user_id):
    world = await seed(db, user_id)
    card = world["card"]
    batch = ImportBatch(
        user_id=user_id, account_id=card.id, connector="viseca_csv", filename="s.csv", file_sha256="a" * 64,
        size_bytes=1, status="committed",
    )  # fmt: skip
    db.add(batch)
    await db.flush()
    await world["t"](
        card, "-12.00", "Cafe", D(2026, 3, 29), import_batch_id=batch.id
    )  # booked from a statement
    db.add(
        Notification(
            user_id=user_id, account_id=card.id, source="viseca_push", external_id="n1",
            event_at=dt.datetime(2026, 3, 10, 12, tzinfo=dt.UTC), received_at=dt.datetime(2026, 3, 10, 12, tzinfo=dt.UTC),
            status="pending_created", parser_version=1,
        )
    )  # fmt: skip
    (silent,) = (await reviewed(db, user_id)).silent_feeds
    assert (
        silent.account_id == card.id
        and silent.silent_days == 21
        and len(silent.statement_transaction_ids) == 1
    )
    # a notification inside the window ends the silence
    db.add(
        Notification(
            user_id=user_id, account_id=card.id, source="viseca_push", external_id="n2",
            event_at=dt.datetime(2026, 3, 30, 12, tzinfo=dt.UTC), received_at=dt.datetime(2026, 3, 30, 12, tzinfo=dt.UTC),
            status="pending_created", parser_version=1,
        )
    )  # fmt: skip
    assert (await reviewed(db, user_id)).silent_feeds == []


async def test_data_quality_counts_and_reproducible_numbers(db, user_id, agent_client):
    client = await agent_client("read")
    uid = client.user.id
    world = await seed(db, uid)
    flagged = await world["t"](
        world["bank"], "-7.00", "Odd", D(2026, 3, 8), needs_review=True, review_reason="possible_duplicate"
    )
    db.add_all(
        [
            Notification(
                user_id=uid, source="viseca_push", external_id=f"u{i}", status=status, parser_version=1,
                event_at=dt.datetime(2026, 3, 9, tzinfo=dt.UTC), received_at=dt.datetime(2026, 3, 9, tzinfo=dt.UTC),
            )
            for i, status in enumerate(("unparsed", "unparsed", "unrouted"))
        ]
    )  # fmt: skip
    await db.flush()

    body = (await client.get("/api/agent/monthly-review?month=2026-03")).json()
    quality = body["data_quality"]
    assert (
        quality["uncategorized"]["count"] == 2
    )  # the salary and the odd one (counted rows without a category)
    assert set(quality["uncategorized"]["transaction_ids"]) == {world["rows"]["salary"].id, flagged.id}
    assert quality["needs_review"]["count"] == 1
    assert (quality["unparsed_notifications"], quality["unrouted_notifications"]) == (2, 1)
    assert [a["name"] for a in quality["unreconciled_accounts"]] == ["Main", "Visa"]
    assert quality["unreconciled_accounts"][0]["expected_through"] == "2026-03-31"

    # every number can be reproduced from the rows its filter names
    async def rows_of(filter_):
        return (await client.get("/api/agent/transactions", params={**filter_, "limit": 200})).json()["items"]

    totals = body["totals"]
    assert sum(-r["amount"] for r in await rows_of(totals["spending_filter"])) == pytest.approx(
        totals["spending"]
    )
    assert sum(r["amount"] for r in await rows_of(totals["income_filter"])) == pytest.approx(totals["income"])
    for line in body["by_category"]:
        rows = await rows_of(line["filter"])
        assert sum(-r["amount"] for r in rows) == pytest.approx(line["spent"]), line["name"]
        assert len(rows) == line["count"]
    uncategorized = await rows_of(quality["uncategorized"]["filter"])
    assert {r["id"] for r in uncategorized} == set(quality["uncategorized"]["transaction_ids"])
    flagged_rows = await rows_of(quality["needs_review"]["filter"])
    assert [r["id"] for r in flagged_rows] == [flagged.id]
    assert all(r["currency"] == "CHF" for r in uncategorized)


async def test_the_month_must_have_started(db, user_id):
    from app.core.errors import Invalid

    with pytest.raises(Invalid):
        await review.monthly_review(db, user_id, D(2027, 1, 1), TODAY)


# --- reminders -----------------------------------------------------------------------------------


async def bank_account(db, uid, **fields):
    return await helpers.account(db, uid, "Main", institution="valiant", **fields)


async def test_reminder_when_statement_missing(db, user_id):
    acct = await bank_account(db, user_id, reconciled_through=D(2026, 2, 28))
    # a card of an institution with a connector and an account with none: only the first kind is reminded
    await helpers.account(db, user_id, "Wallet", kind="cash")
    await helpers.account(db, user_id, "Other", institution="unknown-bank")
    reminders = await review.statement_reminders(db, user_id, D(2026, 4, 6))
    (reminder,) = reminders
    assert reminder.account_id == acct.id and reminder.expected_through == D(2026, 3, 31)
    assert reminder.reconciled_through == D(2026, 2, 28) and reminder.due_since == D(2026, 4, 5)
    # never reconciled counts too
    other = await bank_account_two(db, user_id)
    assert {r.account_id for r in await review.statement_reminders(db, user_id, D(2026, 4, 6))} == {
        acct.id,
        other.id,
    }


async def bank_account_two(db, uid):
    return await helpers.account(db, uid, "Cards", kind="card", institution="viseca")


async def test_no_reminder_before_the_reminder_day(db, user_id):
    await bank_account(db, user_id, reconciled_through=D(2026, 2, 28))
    assert await review.statement_reminders(db, user_id, D(2026, 4, 4)) == []  # day 5 is the default
    assert len(await review.statement_reminders(db, user_id, D(2026, 4, 5))) == 1


async def test_no_reminder_after_import(db, user_id):
    acct = await bank_account(db, user_id, reconciled_through=D(2026, 2, 28))
    assert len(await review.statement_reminders(db, user_id, D(2026, 4, 20))) == 1
    acct.reconciled_through = D(2026, 3, 31)  # what importing March's statement does
    await db.flush()
    assert await review.statement_reminders(db, user_id, D(2026, 4, 20)) == []


async def test_reminder_day_is_a_user_setting(db, agent_client, auth_client):
    uid = auth_client.user.id
    await bank_account(db, uid)
    assert (
        await auth_client.put("/api/settings", json={"settings": {"statement_reminder_day": "40"}})
    ).status_code == 400
    assert (
        await auth_client.put("/api/settings", json={"settings": {"statement_reminder_day": "10"}})
    ).status_code == 200
    assert await review.statement_reminders(db, uid, D(2026, 4, 9)) == []
    assert len(await review.statement_reminders(db, uid, D(2026, 4, 10))) == 1


async def test_reminders_route(db, agent_client):
    client = await agent_client("read")
    await bank_account(db, client.user.id)  # never reconciled
    resp = await client.get("/api/agent/reminders")
    assert resp.status_code == 200
    today = dt.datetime.now(dt.UTC).date()
    assert len(resp.json()) == (1 if today.day >= 5 else 0)


# --- resolving items -----------------------------------------------------------------------------


async def test_resolve_dismiss_flag_and_user_only_kinds(db, agent_client):
    client = await agent_client("write")
    uid = client.user.id
    acct = await helpers.account(db, uid)
    flagged = await helpers.txn(db, uid, acct, "-5.00", needs_review=True, review_reason="possible_duplicate")
    queue = (await client.get("/api/agent/review")).json()
    assert queue["counts"] == {"transaction": 1} and queue["items"][0]["actions"] == ["dismiss"]

    resolved = await client.post(
        f"/api/agent/review/{flagged.id}/resolve", json={"kind": "transaction", "action": "dismiss"}
    )
    assert resolved.status_code == 200, resolved.text
    await db.refresh(flagged)
    assert flagged.needs_review is False
    assert (await client.get("/api/agent/review")).json()["items"] == []
    # accepting a difference or resolving a card bill is not an agent action at all
    for body in (
        {"kind": "batch", "action": "accept_difference"},
        {"kind": "card_statement", "action": "resolve"},
    ):
        assert (await client.post(f"/api/agent/review/{flagged.id}/resolve", json=body)).status_code == 422
    # an action that does not belong to the kind
    bad = await client.post(
        f"/api/agent/review/{flagged.id}/resolve", json={"kind": "deleted_transaction", "action": "dismiss"}
    )
    assert bad.status_code == 400


async def test_resolve_notification_assign_account_and_dismiss(db, agent_client):
    client = await agent_client("write")
    uid = client.user.id
    acct = await helpers.account(db, uid, "Visa", kind="card", institution="viseca", card_last4="1234")
    note = Notification(
        user_id=uid, source="viseca_push", external_id="x1", status="unrouted", parser_version=1,
        event_at=dt.datetime(2026, 3, 9, tzinfo=dt.UTC), received_at=dt.datetime(2026, 3, 9, tzinfo=dt.UTC),
        amount=Decimal("-12.00"), currency="CHF", merchant_raw="Cafe",
    )  # fmt: skip
    gone = Notification(
        user_id=uid, source="viseca_push", external_id="x2", status="unparsed", parser_version=1,
        event_at=dt.datetime(2026, 3, 9, tzinfo=dt.UTC), received_at=dt.datetime(2026, 3, 9, tzinfo=dt.UTC),
    )  # fmt: skip
    db.add_all([note, gone])
    await db.flush()
    assert (
        await client.post(
            f"/api/agent/review/{note.id}/resolve", json={"kind": "notification", "action": "assign_account"}
        )
    ).status_code == 400
    done = await client.post(
        f"/api/agent/review/{note.id}/resolve",
        json={"kind": "notification", "action": "assign_account", "account_id": acct.id},
    )
    assert done.status_code == 200, done.text
    assert done.json()["status"] == "pending_created" and len(done.json()["related_ids"]) == 1
    ignored = await client.post(
        f"/api/agent/review/{gone.id}/resolve", json={"kind": "notification", "action": "dismiss"}
    )
    assert ignored.json()["status"] == "ignored"


async def test_review_queue_filters_by_kind_and_keeps_counts(db, agent_client):
    client = await agent_client("read")
    uid = client.user.id
    acct = await helpers.account(db, uid)
    await helpers.txn(db, uid, acct, "-5.00", needs_review=True, review_reason="possible_duplicate")
    await helpers.txn(db, uid, acct, "-6.00", status="void", void_reason="deleted_by_user")
    everything = (await client.get("/api/agent/review")).json()
    assert everything["counts"] == {"transaction": 1, "deleted_transaction": 1} and everything["total"] == 2
    only = (await client.get("/api/agent/review?kind=deleted_transaction")).json()
    assert only["total"] == 1 and only["counts"] == everything["counts"]


async def test_foreign_account_row_helper_is_scoped(db, user_id):
    # the review of one user never reads another user's rows
    world = await seed(db, user_id)
    other = "00000000-0000-4000-8000-0000000000aa"
    from tests.fixtures.users import ensure_user

    await ensure_user(db, other)
    stranger = Account(user_id=other, name="X", kind="bank", currency="CHF")
    db.add(stranger)
    await db.flush()
    await helpers.txn(db, other, stranger, "-9999.00", date=D(2026, 3, 9))
    assert (await reviewed(db, user_id)).totals.spending == Decimal("1720.00")
    assert world
