"""Ownership checks: every id a client sends must belong to the caller.

For each write route that takes an id (path, body, form field or query), a second
user's id must answer 404 and change nothing, on the UI routers (cookie/JWT auth)
and on the agent routers (API key). A malformed id is a 404 or 422, never a
database error.
"""

from __future__ import annotations

import io
import json
import re
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import select, text

from app.models.account import Account
from app.models.categorization import Category, Merchant
from app.models.import_profile import ImportProfile
from app.models.ledger import Transaction
from app.models.planning import Budget, Milestone, RecurringExpense, SavingsGoal
from app.models.portfolio import StockPosition, StockTransaction

TABLES = [
    "accounts",
    "categories",
    "merchants",
    "categorization_rules",
    "transactions",
    "budgets",
    "recurring_expenses",
    "savings_goals",
    "milestones",
    "import_profiles",
    "stock_positions",
    "stock_transactions",
]

_CSV = b"a,b\n1,2\n"
_MAPPING = json.dumps({"date_col": "a", "amount_col": "b"})


async def _snapshot(db) -> dict[str, list[tuple[Any, ...]]]:
    out = {}
    for table in TABLES:
        rows = (await db.execute(text(f"SELECT * FROM {table} ORDER BY id"))).all()
        out[table] = [tuple(r) for r in rows]
    return out


async def _world(db, owner_id: str) -> dict[str, str]:
    """One of everything for `owner_id`, returned as a name -> id map."""
    account = Account(user_id=owner_id, name="Bank", kind="bank", currency="CHF")
    card = Account(user_id=owner_id, name="Card", kind="card", currency="CHF")
    broker = Account(user_id=owner_id, name="Broker", kind="broker", currency="CHF")
    category = Category(user_id=owner_id, name="Food", type="expense")
    db.add_all([account, card, broker, category])
    await db.flush()
    merchant = Merchant(user_id=owner_id, name="Shop", default_category_id=category.id, is_system=False)
    txn = Transaction(
        user_id=owner_id,
        account_id=account.id,
        date=date(2026, 6, 1),
        merchant="Shop",
        amount=Decimal("-10.00"),
        currency="CHF",
    )
    budget = Budget(
        user_id=owner_id,
        name="B",
        category_id=category.id,
        amount=Decimal("100.00"),
        period="monthly",
        start_date=date(2026, 6, 1),
    )
    recurring = RecurringExpense(
        user_id=owner_id,
        name="Rent",
        amount=Decimal("50.00"),
        frequency="monthly",
        next_due_date=date(2026, 7, 1),
        category_id=category.id,
    )
    goal = SavingsGoal(user_id=owner_id, name="G", target_amount=Decimal("500.00"))
    milestone = Milestone(user_id=owner_id, name="M")
    profile = ImportProfile(user_id=owner_id, name="P", account_id=account.id, mapping={"date_col": "a"})
    position = StockPosition(
        user_id=owner_id,
        account_id=broker.id,
        symbol="ABC",
        name="ABC",
        quantity=Decimal("1"),
        avg_cost_price=Decimal("10"),
        currency="CHF",
    )
    trade = StockTransaction(
        user_id=owner_id,
        account_id=broker.id,
        symbol="CASH",
        type="deposit",
        quantity=Decimal("10"),
        price=Decimal("1"),
        currency="CHF",
        executed_at=datetime(2026, 3, 1, tzinfo=UTC),
    )
    db.add_all([merchant, txn, budget, recurring, goal, milestone, profile, position, trade])
    await db.flush()
    return {
        "account": account.id,
        "card": card.id,
        "category": category.id,
        "category_name": category.name,
        "merchant": merchant.id,
        "txn": txn.id,
        "budget": budget.id,
        "recurring": recurring.id,
        "goal": goal.id,
        "milestone": milestone.id,
        "profile": profile.id,
        "position": position.id,
        "trade": trade.id,
    }


def _fill(value: Any, ctx: dict[str, str]) -> Any:
    if isinstance(value, str):
        return re.sub(r"\{(\w+)\}", lambda m: ctx.get(m.group(1), m.group(0)), value)
    if isinstance(value, dict):
        return {k: _fill(v, ctx) for k, v in value.items()}
    if isinstance(value, list):
        return [_fill(v, ctx) for v in value]
    return value


# (id, method, path, json body, query params, form data); {f_*} is the victim's, {m_*} the caller's.
_ROUTES: list[tuple[str, str, str, dict | None, dict | None, dict | None]] = [
    # transactions
    (
        "txn-create-foreign-account",
        "POST",
        "{base}/transactions",
        {"account_id": "{f_account}", "date": "2026-06-02", "merchant": "X", "amount": "-1"},
        None,
        None,
    ),
    (
        "txn-create-foreign-category",
        "POST",
        "{base}/transactions",
        {
            "account_id": "{m_account}",
            "date": "2026-06-02",
            "merchant": "X",
            "amount": "-1",
            "category_id": "{f_category}",
        },
        None,
        None,
    ),
    (
        "txn-create-malformed-account",
        "POST",
        "{base}/transactions",
        {"account_id": "not-a-uuid", "date": "2026-06-02", "merchant": "X", "amount": "-1"},
        None,
        None,
    ),
    (
        "txn-create-malformed-category",
        "POST",
        "{base}/transactions",
        {
            "account_id": "{m_account}",
            "date": "2026-06-02",
            "merchant": "X",
            "amount": "-1",
            "category_id": "nope",
        },
        None,
        None,
    ),
    ("txn-update-foreign-txn", "PATCH", "{base}/transactions/{f_txn}", {"notes": "x"}, None, None),
    (
        "txn-update-foreign-category",
        "PATCH",
        "{base}/transactions/{m_txn}",
        {"category_id": "{f_category}"},
        None,
        None,
    ),
    (
        "txn-update-malformed-category",
        "PATCH",
        "{base}/transactions/{m_txn}",
        {"category_id": "nope"},
        None,
        None,
    ),
    ("txn-update-malformed-id", "PATCH", "{base}/transactions/nope", {"notes": "x"}, None, None),
    ("txn-delete-foreign", "DELETE", "{base}/transactions/{f_txn}", None, None, None),
    (
        "txn-bulk-delete-foreign",
        "POST",
        "{base}/transactions/bulk-delete",
        {"transaction_ids": ["{m_txn}", "{f_txn}"]},
        None,
        None,
    ),
    (
        "txn-bulk-delete-malformed",
        "POST",
        "{base}/transactions/bulk-delete",
        {"transaction_ids": ["{m_txn}", "nope"]},
        None,
        None,
    ),
    # accounts
    (
        "account-set-balance-foreign",
        "POST",
        "{base}/accounts/{f_account}/set-balance",
        {"balance": "5"},
        None,
        None,
    ),
    (
        "account-set-balance-malformed",
        "POST",
        "{base}/accounts/nope/set-balance",
        {"balance": "5"},
        None,
        None,
    ),
    (
        "account-patterns-foreign",
        "PATCH",
        "{base}/accounts/{f_card}/settlement-patterns",
        {"patterns": ["x"]},
        None,
        None,
    ),
    # budgets
    (
        "budget-create-foreign-category",
        "POST",
        "{base}/budgets",
        {"name": "B", "category_id": "{f_category}", "amount": "10", "start_date": "2026-06-01"},
        None,
        None,
    ),
    (
        "budget-create-malformed-category",
        "POST",
        "{base}/budgets",
        {"name": "B", "category_id": "nope", "amount": "10", "start_date": "2026-06-01"},
        None,
        None,
    ),
    ("budget-delete-foreign", "DELETE", "{base}/budgets/{f_budget}", None, None, None),
    # recurring
    (
        "recurring-create-foreign-category",
        "POST",
        "{base}/recurring",
        {"name": "R", "amount": "5", "next_due_date": "2026-07-01", "category_id": "{f_category}"},
        None,
        None,
    ),
    (
        "recurring-update-foreign-category",
        "PATCH",
        "{base}/recurring/{m_recurring}",
        {"category_id": "{f_category}"},
        None,
        None,
    ),
    ("recurring-update-foreign-id", "PATCH", "{base}/recurring/{f_recurring}", {"name": "x"}, None, None),
    ("recurring-delete-foreign", "DELETE", "{base}/recurring/{f_recurring}", None, None, None),
    # merchants
    (
        "merchant-create-foreign-category",
        "POST",
        "{base}/merchants",
        {"name": "N", "patterns": "n", "default_category_id": "{f_category}"},
        None,
        None,
    ),
    (
        "merchant-update-foreign-category",
        "PATCH",
        "{base}/merchants/{m_merchant}",
        {"default_category_id": "{f_category}"},
        None,
        None,
    ),
    ("merchant-update-foreign-id", "PATCH", "{base}/merchants/{f_merchant}", {"name": "x"}, None, None),
    ("merchant-delete-foreign", "DELETE", "{base}/merchants/{f_merchant}", None, None, None),
    # categories
    (
        "category-create-foreign-parent",
        "POST",
        "{base}/categories",
        {"name": "Sub", "parent_id": "{f_category}"},
        None,
        None,
    ),
    (
        "category-create-malformed-parent",
        "POST",
        "{base}/categories",
        {"name": "Sub", "parent_id": "nope"},
        None,
        None,
    ),
    # goals and milestones
    ("goal-delete-foreign", "DELETE", "{base}/goals/{f_goal}", None, None, None),
    ("goal-update-foreign", "PATCH", "{base}/goals/{f_goal}", {"name": "x"}, None, None),
    (
        "milestone-update-foreign",
        "PATCH",
        "{base}/milestones/{f_milestone}",
        None,
        {"achieved": "true"},
        None,
    ),
    ("milestone-delete-foreign", "DELETE", "{base}/milestones/{f_milestone}", None, None, None),
    # trades and positions
    ("trade-update-foreign", "PATCH", "{base}/trades/{f_trade}", {"symbol": "ZZZ"}, None, None),
    ("trade-delete-foreign", "DELETE", "{base}/trades/{f_trade}", None, None, None),
    ("position-update-foreign", "PATCH", "{portfolio}/{f_position}", {"quantity": "9"}, None, None),
    ("position-delete-foreign", "DELETE", "{portfolio}/{f_position}", None, None, None),
    # imports
    ("import-csv-foreign-account", "POST", "{import}/csv", None, None, {"account_id": "{f_account}"}),
    ("import-csv-malformed-account", "POST", "{import}/csv", None, None, {"account_id": "nope"}),
    (
        "import-mapped-foreign-account",
        "POST",
        "{import}/csv/mapped",
        None,
        None,
        {"account_id": "{f_account}", "mapping": _MAPPING, "save_as_profile_name": "p"},
    ),
    (
        "import-mapped-malformed-account",
        "POST",
        "{import}/csv/mapped",
        None,
        None,
        {"account_id": "nope", "mapping": _MAPPING},
    ),
    (
        "profile-create-foreign-account",
        "POST",
        "{import}/profiles",
        {"name": "P2", "account_id": "{f_account}", "mapping": {"date_col": "a"}},
        None,
        None,
    ),
    (
        "profile-create-malformed-account",
        "POST",
        "{import}/profiles",
        {"name": "P2", "account_id": "nope", "mapping": {"date_col": "a"}},
        None,
        None,
    ),
    ("profile-delete-foreign", "DELETE", "{import}/profiles/{f_profile}", None, None, None),
    # categorize
    (
        "categorize-manual-foreign-txn",
        "POST",
        "{base}/categorize/manual",
        {"transaction_id": "{f_txn}", "category_id": "{m_category}"},
        None,
        None,
    ),
    (
        "categorize-manual-foreign-category",
        "POST",
        "{base}/categorize/manual",
        {"transaction_id": "{m_txn}", "category_id": "{f_category}"},
        None,
        None,
    ),
    (
        "categorize-bulk-foreign-txn",
        "POST",
        "{base}/categorize/bulk-manual",
        {"transaction_ids": ["{m_txn}", "{f_txn}"], "category_id": "{m_category}"},
        None,
        None,
    ),
    (
        "categorize-bulk-foreign-category",
        "POST",
        "{base}/categorize/bulk-manual",
        {"transaction_ids": ["{m_txn}"], "category_id": "{f_category}"},
        None,
        None,
    ),
    (
        "categorize-ai-foreign-txn",
        "POST",
        "{base}/categorize/ai",
        {"transaction_ids": ["{m_txn}", "{f_txn}"]},
        None,
        None,
    ),
]

# Routes that exist on one surface only (the other has different paths or shapes).
_AGENT_ONLY = {
    "goal-delete-foreign",
    "milestone-delete-foreign",
    "trade-update-foreign",
    "trade-delete-foreign",
}
_UI_ONLY = {
    "goal-update-foreign",
    "category-create-foreign-parent",
    "category-create-malformed-parent",
    "position-update-foreign",
    "position-delete-foreign",
    "import-csv-foreign-account",
    "import-csv-malformed-account",
    "import-mapped-foreign-account",
    "import-mapped-malformed-account",
    "profile-create-foreign-account",
    "profile-create-malformed-account",
    "profile-delete-foreign",
    "categorize-manual-foreign-txn",
    "categorize-manual-foreign-category",
    "categorize-bulk-foreign-txn",
    "categorize-bulk-foreign-category",
    "categorize-ai-foreign-txn",
}
_UI_PATHS = {"base": "/api/dashboard", "import": "/api/import", "portfolio": "/api/dashboard/portfolio"}
_AGENT_PATHS = {"base": "/api/agent", "import": "/api/agent/import", "portfolio": "/api/agent"}
_UI = [r for r in _ROUTES if r[0] not in _AGENT_ONLY]
_AGENT = [r for r in _ROUTES if r[0] not in _UI_ONLY]
# Agent routes whose shape differs from the UI router.
_AGENT_EXTRA: list[tuple[str, str, str, dict | None, dict | None, dict | None]] = [
    (
        "agent-categorize-foreign-txn",
        "POST",
        "/api/agent/categorize",
        None,
        {"category_name": "Food", "transaction_id": "{f_txn}"},
        None,
    ),
    (
        "agent-categorize-bulk-foreign-txn",
        "POST",
        "/api/agent/categorize/bulk",
        {"transaction_ids": ["{m_txn}", "{f_txn}"], "category_name": "Food"},
        None,
        None,
    ),
    (
        "agent-import-mapped-foreign-account",
        "POST",
        "/api/agent/import/mapped",
        None,
        None,
        {"account_id": "{f_account}", "mapping": _MAPPING, "save_as_profile_name": "p"},
    ),
    (
        "agent-import-mapped-malformed-account",
        "POST",
        "/api/agent/import/mapped",
        None,
        None,
        {"account_id": "nope", "mapping": _MAPPING},
    ),
]


def _case_ids(cases):
    return [c[0] for c in cases]


async def _send(client, method, path, body, params, form):
    kwargs: dict[str, Any] = {}
    if body is not None:
        kwargs["json"] = body
    if params is not None:
        kwargs["params"] = params
    if form is not None:
        kwargs["data"] = form
        kwargs["files"] = {"file": ("s.csv", io.BytesIO(_CSV), "text/csv")}
    return await client.request(method, path, **kwargs)


async def _run(db, client, user, case, paths):
    _, method, path, body, params, form = case
    victim = await user()
    ctx = {f"f_{k}": v for k, v in (await _world(db, victim.id)).items()}
    ctx.update({f"m_{k}": v for k, v in (await _world(db, client.user.id)).items()})
    ctx.update(paths)
    before = await _snapshot(db)
    resp = await _send(
        client, method, _fill(path, ctx), _fill(body, ctx), _fill(params, ctx), _fill(form, ctx)
    )
    assert resp.status_code in (404, 422), (resp.status_code, resp.text)
    if "malformed" not in case[0] and resp.status_code == 422:
        pytest.fail(f"expected 404 for a foreign id, got 422: {resp.text}")
    assert await _snapshot(db) == before


@pytest.mark.parametrize("case", _UI, ids=_case_ids(_UI))
async def test_ui_foreign_id_is_404_and_changes_nothing(db, auth_client, user, case):
    await _run(db, auth_client, user, case, _UI_PATHS)


@pytest.mark.parametrize("case", _AGENT + _AGENT_EXTRA, ids=_case_ids(_AGENT + _AGENT_EXTRA))
async def test_agent_foreign_id_is_404_and_changes_nothing(db, agent_client, user, case):
    client = await agent_client("write")
    await _run(db, client, user, case, _AGENT_PATHS)


async def test_import_into_foreign_account_404(db, auth_client, user):
    """The caller-supplied account of POST /api/import/csv must be the caller's."""
    victim = await user()
    foreign = await _world(db, victim.id)
    before = await _snapshot(db)
    resp = await auth_client.post(
        "/api/import/csv",
        data={"account_id": foreign["account"]},
        files={"file": ("s.csv", io.BytesIO(_CSV), "text/csv")},
    )
    assert resp.status_code == 404
    assert await _snapshot(db) == before


async def test_own_ids_still_work(db, auth_client):
    mine = await _world(db, auth_client.user.id)
    resp = await auth_client.post(
        "/api/dashboard/transactions",
        json={
            "account_id": mine["account"],
            "date": "2026-06-02",
            "merchant": "X",
            "amount": "-1",
            "category_id": mine["category"],
        },
    )
    assert resp.status_code == 200
    new_id = resp.json()["id"]
    resp = await auth_client.post(
        "/api/dashboard/transactions/bulk-delete", json={"transaction_ids": [new_id, mine["txn"]]}
    )
    assert resp.status_code == 200
    assert resp.json()["deleted"] == 2


async def test_import_row_failure_keeps_the_rest_of_the_batch(db, auth_client, monkeypatch):
    """One failing row is reported and skipped; the other rows are still imported."""
    from app.services import csv_import

    mine = await _world(db, auth_client.user.id)
    rows = [
        {
            "date": date(2026, 5, d),
            "amount": Decimal(f"-{d}.00"),
            "description": f"Row {d}",
            "reference": f"REF-{d}",
        }
        for d in (1, 2, 3)
    ]
    real = csv_import.categorize_transaction

    async def bad_category(db_, user_id, desc, *args, **kwargs):
        result = await real(db_, user_id, desc, *args, **kwargs)
        if desc == "Row 2":
            # A category of another user violates the composite foreign key at flush.
            other = Category(user_id=(await _other_user_id(db_)), name="Foreign", type="expense")
            db_.add(other)
            await db_.flush()
            return other.id, result[1], result[2], result[3]
        return result

    async def _other_user_id(db_):
        from tests.fixtures.users import ensure_user

        return (await ensure_user(db_, "00000000-0000-4000-8000-000000000009")).id

    monkeypatch.setattr(csv_import, "categorize_transaction", bad_category)
    result = await csv_import.import_transactions(
        db,
        auth_client.user.id,
        mine["account"],
        "",
        use_ai=False,
        pre_parsed=rows,
        source_format="mapped_csv",
    )
    assert result["imported"] == 2
    assert result["failed"] == 1
    refs = (
        await db.execute(select(Transaction.external_ref).where(Transaction.user_id == auth_client.user.id))
    ).scalars()
    assert {"REF-1", "REF-3"} <= set(refs)
