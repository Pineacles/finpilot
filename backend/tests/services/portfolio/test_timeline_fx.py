"""Value timeline: each date uses that date's FX rate, falls back to the nearest earlier one and says so."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

from app.models.account import Account
from app.models.portfolio import StockTransaction
from app.services.portfolio import timeline

BASE = "CHF"


async def _seed(db, user_id, trades):
    acct = Account(user_id=user_id, name="Portfolio", kind="broker", currency=BASE)
    db.add(acct)
    await db.flush()
    for t in trades:
        db.add(StockTransaction(user_id=user_id, account_id=acct.id, fees=0, **t))
    await db.commit()


def _deposit(day: int, amount="10000"):
    return dict(
        symbol="CASH", type="deposit", quantity=Decimal(amount), price=1, currency=BASE,
        executed_at=datetime(2026, 4, day, tzinfo=UTC),
    )  # fmt: skip


def _buy(day: int, cash_amount: str | None = "-900"):
    """10 x 100 USD booked at 0.90: 900 CHF leave the cash (None = booked without touching cash)."""
    return dict(
        symbol="ACME", type="buy", quantity=10, price=100, currency="USD",
        executed_at=datetime(2026, 4, day, tzinfo=UTC),
        cash_amount=Decimal(cash_amount) if cash_amount is not None else None,
    )  # fmt: skip


async def _run(db, user_id, closes, fx_history, current_rate="2.0"):
    async def fake_history(sym, range="1y", interval="1d"):
        return [{"date": d, "close": Decimal(c)} for d, c in closes.items()]

    async def fake_fx_history(from_ccy, to_ccy, range="1y"):
        return {d: Decimal(r) for d, r in fx_history.items()}

    async def fake_fx(from_ccy, to_ccy):
        return Decimal(current_rate)

    with (
        patch.object(timeline, "get_history", side_effect=fake_history),
        patch.object(timeline, "get_fx_history", side_effect=fake_fx_history),
        patch.object(timeline, "get_fx_rate", side_effect=fake_fx),
    ):
        return {p["date"]: p for p in await timeline.build_value_timeline(db, user_id)}


async def test_each_date_uses_its_own_fx_rate(db, user_id):
    await _seed(db, user_id, [_deposit(1), _buy(1)])
    pts = await _run(
        db, user_id,
        closes={"2026-04-01": "100", "2026-04-02": "100"},
        fx_history={"2026-04-01": "0.90", "2026-04-02": "0.95"},
    )  # fmt: skip
    # buy cost 1000 USD at 0.90 = 900 CHF; cash 9100; holding at 0.90 / 0.95
    assert pts["2026-04-01"]["value"] == Decimal("10000.00")
    assert pts["2026-04-02"]["value"] == Decimal("10050.00")
    assert pts["2026-04-01"]["fx_fallback"] is False
    assert pts["2026-04-02"]["fx_fallback"] is False


async def test_missing_date_uses_nearest_earlier_rate_and_is_marked(db, user_id):
    await _seed(db, user_id, [_deposit(1), _buy(1)])
    pts = await _run(
        db, user_id,
        closes={"2026-04-01": "100", "2026-04-03": "100"},
        fx_history={"2026-04-01": "0.90", "2026-04-02": "0.92"},
    )  # fmt: skip
    assert pts["2026-04-03"]["value"] == Decimal("9100.00") + Decimal("920.00")
    assert pts["2026-04-03"]["fx_fallback"] is True
    assert pts["2026-04-01"]["fx_fallback"] is False


async def test_no_history_falls_back_to_the_current_rate_and_is_marked(db, user_id):
    await _seed(db, user_id, [_deposit(1), _buy(1, "-800")])
    pts = await _run(db, user_id, closes={"2026-04-01": "100"}, fx_history={}, current_rate="0.80")
    assert pts["2026-04-01"]["value"] == Decimal("10000.00")  # 10000 - 800 + 800
    assert pts["2026-04-01"]["fx_fallback"] is True


async def test_base_currency_only_portfolio_never_needs_a_fallback(db, user_id):
    await _seed(db, user_id, [_deposit(1)])
    pts = await _run(db, user_id, closes={}, fx_history={})
    assert pts["2026-04-01"]["fx_fallback"] is False


async def test_timeline_scales_linearly_with_the_number_of_trades(db, user_id):
    start = datetime(2014, 1, 1, tzinfo=UTC)
    rows = [_deposit(1, "1000000")]
    rows[0]["executed_at"] = start
    for n in range(1, 3000):
        rows.append(
            dict(
                symbol="CASH",
                type="deposit",
                quantity=Decimal(1),
                price=1,
                currency=BASE,
                executed_at=start + timedelta(days=n),
            )
        )
    await _seed(db, user_id, rows)
    started = time.perf_counter()
    pts = await _run(db, user_id, closes={}, fx_history={})
    elapsed = time.perf_counter() - started
    assert len(pts) == 3000
    assert elapsed < 3.0
