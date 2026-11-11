"""Money and time paths: exact Decimal sums, user-timezone periods, no hardcoded currency."""

from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal
from pathlib import Path

import pytest

from app.core import clock
from app.models.account import Account
from app.models.ledger import Transaction
from app.models.planning import Budget
from app.schemas.finance import BudgetCreate
from app.services import budget_service, stats_service

APP_DIR = Path(__file__).resolve().parents[2] / "app"


async def _account(db, user_id: str) -> Account:
    acct = Account(user_id=user_id, name="Bank", kind="bank", currency="CHF")
    db.add(acct)
    await db.flush()
    return acct


async def test_sum_of_thirds_is_exact(db, user_id):
    acct = await _account(db, user_id)
    db.add_all(
        Transaction(
            user_id=user_id,
            account_id=acct.id,
            date=dt.date(2026, 1, 10 + i),
            merchant=f"Shop {i}",
            amount=Decimal("-0.10"),
            currency="CHF",
        )
        for i in range(3)
    )
    await db.commit()

    stats = await stats_service.monthly_stats(db, user_id, year=2026, month=1)

    assert stats["summary"]["expenses"] == Decimal("0.30")
    assert isinstance(stats["summary"]["expenses"], Decimal)
    assert sum(float(Decimal("0.10")) for _ in range(3)) != 0.3  # the float failure this prevents
    assert stats["categories"][0]["total"] == Decimal("0.30")
    assert stats["spending_velocity"][-1]["cumulative"] == Decimal("0.30")


async def test_budget_period_uses_user_timezone(db, user_id, monkeypatch):
    # 23:30 UTC on 31 March is already 1 April in Zurich, still 31 March in Los Angeles.
    monkeypatch.setattr(clock, "utcnow", lambda: dt.datetime(2026, 3, 31, 23, 30, tzinfo=dt.UTC))
    acct = await _account(db, user_id)
    await budget_service.create_budget(
        db, user_id, BudgetCreate(name="All", amount=Decimal("100"), start_date=dt.date(2026, 1, 1))
    )
    db.add_all(
        [
            Transaction(
                user_id=user_id,
                account_id=acct.id,
                date=dt.date(2026, 3, 15),
                merchant="March shop",
                amount=Decimal("-30.00"),
                currency="CHF",
            ),
            Transaction(
                user_id=user_id,
                account_id=acct.id,
                date=dt.date(2026, 4, 1),
                merchant="April shop",
                amount=Decimal("-10.00"),
                currency="CHF",
            ),
        ]
    )
    await db.commit()

    from app.models.user import User

    user = await db.get(User, user_id)
    assert user is not None

    user.timezone = "Europe/Zurich"
    await db.commit()
    (budget,) = await budget_service.list_budgets(db, user_id)
    assert budget.spent == Decimal("10.00")
    assert budget.remaining == Decimal("90.00")

    user.timezone = "America/Los_Angeles"
    await db.commit()
    (budget,) = await budget_service.list_budgets(db, user_id)
    assert budget.spent == Decimal("30.00")
    assert isinstance(budget.remaining, Decimal)

    assert (await db.get(Budget, budget.id)) is not None


# Files that may name the default currency literally: the settings module, and the
# model column defaults, which another package moves to settings.DEFAULT_CURRENCY.
_CHF_ALLOWED = {
    "core/config.py",
    "models/account.py",
    "models/ledger.py",
    "models/planning.py",
    "models/portfolio.py",
    "models/user.py",
}
_CHF_LITERAL = re.compile(r"""["']CHF["']""")


def test_no_chf_literal_in_app():
    offenders = []
    for path in sorted(APP_DIR.rglob("*.py")):
        rel = path.relative_to(APP_DIR).as_posix()
        if rel in _CHF_ALLOWED:
            continue
        for number, line in enumerate(path.read_text().splitlines(), start=1):
            if _CHF_LITERAL.search(line) and "allow-chf-literal" not in line:
                offenders.append(f"{rel}:{number}: {line.strip()}")
    assert not offenders, "hardcoded CHF literal(s):\n" + "\n".join(offenders)


def test_no_naive_time_calls_in_app():
    pattern = re.compile(r"date\.today\(\)|datetime\.now\(\)|datetime\.utcnow\(\)")
    offenders = []
    for path in sorted(APP_DIR.rglob("*.py")):
        rel = path.relative_to(APP_DIR).as_posix()
        if rel in {"core/clock.py", "core/money.py"} or rel.startswith("models/"):
            continue
        for number, line in enumerate(path.read_text().splitlines(), start=1):
            if pattern.search(line):
                offenders.append(f"{rel}:{number}: {line.strip()}")
    assert not offenders, "naive time call(s):\n" + "\n".join(offenders)


@pytest.mark.parametrize("name", ["MONEY", "QTY", "PRICE", "RATE", "CONFIDENCE", "PERCENT"])
def test_numeric_column_types_return_decimal(name):
    from app.models import types

    assert getattr(types, name).asdecimal is True


async def test_store_quote_keeps_pence_code_real_timestamp_and_clamps_change_pct(db):
    from app.models.portfolio import Quote
    from app.services import portfolio_service

    fetched = dt.datetime(2026, 3, 1, 12, 0, tzinfo=dt.UTC)
    quote = {
        "price": Decimal("33.405"),
        "currency": "GBP",
        "quoted_currency": "GBp",
        "quoted_price": Decimal("3340.5"),
        "change": Decimal("1.5"),
        "change_pct": Decimal("123456789.123456"),  # tiny previous close: overflows NUMERIC(9,4)
        "as_of": fetched,
        "quote_fetch_failed": True,  # cached fallback, not a fresh fetch
    }
    await portfolio_service.store_quote(db, "SHEL.L", quote)

    row = await db.get(Quote, "SHEL.L")
    assert row is not None
    await db.refresh(row)
    assert row.currency == "GBp"
    assert row.price == Decimal("3340.500000")
    assert row.change_pct is None
    assert row.as_of == fetched
    assert row.fetched_at == fetched
    assert portfolio_service.last_price_major(row) == Decimal("33.405")
