"""Category colour rebalancing: the pure assignment and one run against the database."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from app.models.account import Account
from app.models.categorization import Category
from app.models.ledger import Transaction
from app.services.colors import assign_distinct, plan_category_colors, rebalance_category_colors


def test_categories_already_in_rank_order_change_nothing():
    assert assign_distinct([("a", 0), ("b", 1), ("c", 2)]) == []


def test_the_top_get_the_slots_in_palette_order_by_rank():
    changes = assign_distinct([("a", 2), ("b", 2), ("c", 3)])
    assert changes == [("a", 2, 0), ("b", 2, 1), ("c", 3, 2)]


def test_only_categories_whose_index_differs_from_their_rank_change():
    ranked = [("a", 0), ("b", 4), ("c", 2), ("d", None), ("e", 9), ("f", 5)]
    assert assign_distinct(ranked) == [("b", 4, 1), ("d", None, 3), ("e", 9, 4)]


def test_fewer_than_six_categories_use_the_first_slots():
    assert assign_distinct([("a", 5), ("b", 5)]) == [("a", 5, 0), ("b", 5, 1)]
    assert assign_distinct([]) == []


def test_only_the_top_are_changed_and_never_more_than_the_slots():
    ranked = [(f"c{i}", 0) for i in range(8)]
    assert {cid for cid, _o, _n in assign_distinct(ranked, top=8)} == {f"c{i}" for i in range(1, 6)}
    assert assign_distinct(ranked, top=2) == [("c1", 0, 1)]


async def _setup(db, user_id):
    acct = Account(user_id=user_id, name="Bank", kind="bank", currency="CHF")
    db.add(acct)
    await db.flush()
    return acct


async def _category(db, user_id, name, index, type_="expense"):
    cat = Category(user_id=user_id, name=name, type=type_, color_index=index)
    db.add(cat)
    await db.flush()
    return cat


def _spend(user_id, acct, cat, amount, day=date(2026, 5, 10)):
    return Transaction(
        user_id=user_id, account_id=acct.id, date=day, merchant="m", amount=Decimal(-amount),
        currency="CHF", category_id=cat.id,
    )  # fmt: skip


async def test_rebalance_ranks_by_spending_and_leaves_the_rest_alone(db, user_id):
    acct = await _setup(db, user_id)
    big = await _category(db, user_id, "Big", 1)
    mid = await _category(db, user_id, "Mid", 1)
    small = await _category(db, user_id, "Small", 1)
    old = await _category(db, user_id, "Old", 1)  # only spent outside the window
    transfer = await _category(db, user_id, "Move", 1, type_="transfer")
    unspent = await _category(db, user_id, "Unspent", 1)
    db.add_all(
        [
            _spend(user_id, acct, big, 300),
            _spend(user_id, acct, mid, 200),
            _spend(user_id, acct, small, 100),
            _spend(user_id, acct, old, 900, day=date(2024, 1, 5)),
            _spend(user_id, acct, transfer, 800),
        ]
    )
    await db.flush()
    today = date(2026, 6, 1)

    plan = await plan_category_colors(db, user_id, today)
    assert [(cid, o, n) for cid, o, n in plan] == [(big.id, 1, 0), (small.id, 1, 2)]
    await db.refresh(big)
    assert big.color_index == 1  # planning writes nothing

    changes = await rebalance_category_colors(db, user_id, today)
    assert changes == plan
    for cat in (big, mid, small, old, transfer, unspent):
        await db.refresh(cat)
    assert (big.color_index, mid.color_index, small.color_index) == (0, 1, 2)
    assert (old.color_index, transfer.color_index, unspent.color_index) == (1, 1, 1)
    assert await rebalance_category_colors(db, user_id, today) == []  # idempotent
