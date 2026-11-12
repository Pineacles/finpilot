"""P6-08 money review: pay-period safe to spend, payday rollover, split upkeep, transfer parts."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy import select

from app.ingest import apply as ingest_apply
from app.models.categorization import Category
from app.models.ledger import Transaction, TransactionSplit
from app.models.planning import RecurringExpense
from app.services import month_summary, stats
from tests.ingest.helpers import make_account


def d(value: object) -> Decimal:
    return Decimal(str(value))


async def _txn(db, uid, acct, day, amount, *, status="booked", kind="regular", **kw):
    row = Transaction(
        user_id=uid,
        account_id=acct,
        status=status,
        kind=kind,
        date=day,
        amount=Decimal(amount),
        currency="CHF",
        merchant=kw.pop("merchant", "Shop"),
        source=kw.pop("source", "manual"),
        **kw,
    )
    db.add(row)
    await db.flush()
    return row


async def _cat(db, uid, name, type_="expense"):
    c = Category(user_id=uid, name=name, type=type_)
    db.add(c)
    await db.flush()
    return c


def _today(monkeypatch, module, day):
    async def fake(db, user_id):
        return day

    monkeypatch.setattr(module, "user_today", fake)


# 1. safe to spend uses the pay period on both sides
async def test_safe_to_spend_between_payday_and_month_end(db, auth_client, monkeypatch):
    _today(monkeypatch, month_summary, dt.date(2026, 11, 26))
    uid = auth_client.user.id
    bank = await make_account(db, uid)
    await _txn(db, uid, bank.id, dt.date(2026, 11, 10), "-2800")  # last period: not counted
    await _txn(db, uid, bank.id, dt.date(2026, 11, 25), "-100")
    await _txn(db, uid, bank.id, dt.date(2026, 11, 26), "-50")
    db.add(
        RecurringExpense(
            user_id=uid, name="Rent", amount=d(1500), frequency="monthly", next_due_date=dt.date(2026, 12, 1)
        )
    )
    await db.flush()
    await auth_client.put(
        "/api/settings", json={"settings": {"payday": "25", "monthly_spending_plan": "3000"}}
    )
    body = (await auth_client.get("/api/dashboard/month-summary")).json()
    assert body["period_start"] == "2026-11-25"
    assert d(body["spent_period"]["total"]) == 150
    assert d(body["spent"]["total"]) == 2950  # the calendar month figure stays
    assert d(body["safe_to_spend"]) == 3000 - 150 - 1500


# 2. the next payday exists on the last day before an early, weekend-moved payday
def test_next_payday_when_next_months_payday_is_in_this_month():
    # payday 1: Nov 1 2026 is a Sunday, paid Friday Oct 30. On Saturday Oct 31 both are past.
    assert month_summary.next_payday(dt.date(2026, 10, 31), 1) == dt.date(2026, 12, 1)
    assert month_summary.period_start(dt.date(2026, 10, 31), 1) == dt.date(2026, 10, 30)


async def test_month_summary_on_saturday_before_moved_payday(db, auth_client, monkeypatch):
    _today(monkeypatch, month_summary, dt.date(2026, 10, 31))
    await auth_client.put("/api/settings", json={"settings": {"payday": "1", "monthly_spending_plan": "100"}})
    res = await auth_client.get("/api/dashboard/month-summary")
    assert res.status_code == 200
    assert res.json()["next_payday"] == "2026-12-01"


# 3. a statement merge that changes the amount keeps the parts equal to the amount
async def test_split_follows_statement_amount(db, auth_client, monkeypatch):
    _today(monkeypatch, stats, dt.date(2026, 11, 12))
    uid = auth_client.user.id
    bank = await make_account(db, uid, name="Bank")
    card = await make_account(
        db, uid, name="Card", kind="card", iban=None, institution="viseca", settlement_account_id=bank.id
    )
    a, b = await _cat(db, uid, "Food"), await _cat(db, uid, "Books")
    row = await _txn(
        db,
        uid,
        card.id,
        dt.date(2026, 11, 5),
        "-19.40",
        status="pending",
        amount_estimated=True,
        original_amount=d("-20"),
        original_currency="USD",
    )
    r = await auth_client.put(
        f"/api/dashboard/transactions/{row.id}/splits",
        json={"parts": [{"category_id": a.id, "amount": "10"}, {"category_id": b.id, "amount": "9.40"}]},
    )
    assert r.status_code == 200, r.text
    facts = ingest_apply.row_facts(row)
    facts["amount"] = "-19.62"
    facts["booking_date"] = "2026-11-07"
    ingest_apply.apply_facts(row, facts)
    await db.flush()
    parts = (
        (await db.execute(select(TransactionSplit).where(TransactionSplit.transaction_id == row.id)))
        .scalars()
        .all()
    )
    assert sum(p.amount for p in parts) == d("-19.62")
    assert all(p.amount < 0 for p in parts)
    assert row.needs_review and row.review_reason == "split_rescaled"
    m = await stats.monthly_stats(db, uid, 2026, 11)
    assert m["summary"]["expenses"] == d("19.62")
    assert sum(c["total"] for c in m["categories"]) == d("19.62")


async def test_bulk_recategorise_keeps_other_splits(db, auth_client):
    uid = auth_client.user.id
    bank = await make_account(db, uid)
    a, b, c = await _cat(db, uid, "Food"), await _cat(db, uid, "Books"), await _cat(db, uid, "Fun")
    first = await _txn(db, uid, bank.id, dt.date(2026, 11, 5), "-20", merchant="Kiosk", category_id=a.id)
    plain = await _txn(db, uid, bank.id, dt.date(2026, 11, 6), "-5", merchant="Kiosk", category_id=a.id)
    split = await _txn(db, uid, bank.id, dt.date(2026, 11, 7), "-30", merchant="Kiosk", category_id=a.id)
    res = await auth_client.put(
        f"/api/dashboard/transactions/{split.id}/splits",
        json={"parts": [{"category_id": a.id, "amount": "10"}, {"category_id": b.id, "amount": "20"}]},
    )
    assert res.status_code == 200
    res = await auth_client.patch(
        f"/api/dashboard/transactions/{first.id}",
        json={"category_id": c.id, "apply_category_to_all": True},
    )
    assert res.status_code == 200, res.text
    assert res.json()["bulk_skipped_split"] == 1
    await db.refresh(plain)
    assert plain.category_id == c.id
    kept = (
        (await db.execute(select(TransactionSplit).where(TransactionSplit.transaction_id == split.id)))
        .scalars()
        .all()
    )
    assert len(kept) == 2


# 4. the transfer-category rule applies to the line category
async def test_split_part_in_transfer_category(db, auth_client, monkeypatch):
    _today(monkeypatch, stats, dt.date(2026, 11, 12))
    uid = auth_client.user.id
    bank = await make_account(db, uid)
    food = await _cat(db, uid, "Food")
    friend = await _cat(db, uid, "Friend payback", "transfer")
    row = await _txn(db, uid, bank.id, dt.date(2026, 11, 5), "-100")
    r = await auth_client.put(
        f"/api/dashboard/transactions/{row.id}/splits",
        json={
            "parts": [{"category_id": food.id, "amount": "60"}, {"category_id": friend.id, "amount": "40"}]
        },
    )
    assert r.status_code == 200
    m = await stats.monthly_stats(db, uid, 2026, 11)
    assert m["summary"]["expenses"] == 60
    assert [c["name"] for c in m["categories"]] == ["Food"]
    row2 = await _txn(db, uid, bank.id, dt.date(2026, 11, 6), "-50", category_id=friend.id)
    r = await auth_client.put(
        f"/api/dashboard/transactions/{row2.id}/splits",
        json={
            "parts": [{"category_id": food.id, "amount": "30"}, {"category_id": friend.id, "amount": "20"}]
        },
    )
    assert r.status_code == 200
    m = await stats.monthly_stats(db, uid, 2026, 11)
    assert m["summary"]["expenses"] == 90
    assert sum(c["total"] for c in m["categories"]) == 90
    assert await stats.spent_between(db, uid, dt.date(2026, 11, 1), dt.date(2026, 11, 30)) == 90
    cashflow = await stats.cashflow(db, uid, 1)
    assert cashflow[0].expenses == 90


# 10. a recurring item already booked this period is not still due
async def test_still_due_skips_items_already_booked(db, auth_client, monkeypatch):
    _today(monkeypatch, month_summary, dt.date(2026, 11, 12))
    uid = auth_client.user.id
    bank = await make_account(db, uid)
    db.add_all(
        [
            RecurringExpense(
                user_id=uid,
                name="Gym",
                amount=d(40),
                frequency="monthly",
                next_due_date=dt.date(2026, 11, 20),
            ),
            RecurringExpense(
                user_id=uid,
                name="Phone",
                amount=d(30),
                frequency="monthly",
                next_due_date=dt.date(2026, 11, 22),
            ),
        ]
    )
    await _txn(db, uid, bank.id, dt.date(2026, 11, 10), "-40.50", merchant="gym")  # paid early
    await db.flush()
    await auth_client.put(
        "/api/settings", json={"settings": {"payday": "25", "monthly_spending_plan": "1000"}}
    )
    body = (await auth_client.get("/api/dashboard/month-summary")).json()
    assert [i["name"] for i in body["still_due"]["items"]] == ["Phone"]
    assert d(body["still_due"]["total"]) == 30


# 11. a budget move is one transaction
async def _budget(auth_client, name, amount, category_id):
    res = await auth_client.post(
        "/api/dashboard/budgets",
        json={"name": name, "amount": amount, "category_id": category_id, "start_date": "2026-11-01"},
    )
    assert res.status_code == 200, res.text
    return res.json()["id"]


async def test_budget_move_is_atomic(db, auth_client):
    uid = auth_client.user.id
    a, b = await _cat(db, uid, "Food"), await _cat(db, uid, "Fun")
    await db.commit()
    hot = await _budget(auth_client, "Fun", "100", b.id)
    donor = await _budget(auth_client, "Food", "300", a.id)
    res = await auth_client.post(
        "/api/dashboard/budgets/move", json={"from_id": donor, "to_id": hot, "amount": "50"}
    )
    assert res.status_code == 200, res.text
    gave, got = res.json()
    assert (gave["id"], d(gave["amount"])) == (donor, 250)
    assert (got["id"], d(got["amount"])) == (hot, 150)
    # more than the donor has: refused, nothing changes
    res = await auth_client.post(
        "/api/dashboard/budgets/move", json={"from_id": donor, "to_id": hot, "amount": "251"}
    )
    assert res.status_code == 422
    res = await auth_client.post(
        "/api/dashboard/budgets/move", json={"from_id": donor, "to_id": donor, "amount": "5"}
    )
    assert res.status_code == 422
    res = await auth_client.post(
        "/api/dashboard/budgets/move", json={"from_id": donor, "to_id": "nope", "amount": "5"}
    )
    assert res.status_code in (404, 422)
    listed = {x["id"]: d(x["amount"]) for x in (await auth_client.get("/api/dashboard/budgets")).json()}
    assert listed == {donor: 250, hot: 150}
