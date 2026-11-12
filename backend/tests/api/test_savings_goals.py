"""finance.py savings-goal endpoints: progress must be computed from real
total wealth (portfolio + cash + bank balance), not the manual
SavingsGoal.current_amount column, which the UI never updates and so stays
0 forever. The agent API shows the same figure (`services/goals.py`) via
the shared app.services.portfolio.positions.compute_total_wealth.

Endpoint handlers called directly (no HTTP transport), matching the pattern
in tests/api/test_watchlist_endpoints.py.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from app.api.endpoints.finance import create_goal, list_goals, update_goal
from app.models.account import Account
from app.models.ledger import Transaction
from app.models.planning import SavingsGoal
from app.schemas.finance import SavingsGoalCreate, SavingsGoalUpdate


class FakeUser:
    def __init__(self, user_id: str):
        self.id = user_id


async def _fund_bank_balance(db, user_id: str, amount: Decimal) -> None:
    acct = Account(user_id=user_id, name="Bank", kind="bank", currency="CHF")
    db.add(acct)
    await db.flush()
    db.add(
        Transaction(
            user_id=user_id,
            account_id=acct.id,
            date=date(2026, 1, 5),
            merchant="Employer",
            amount=amount,
            currency="CHF",
        )
    )
    await db.commit()


async def test_list_goals_computes_progress_from_total_wealth_not_manual_field(db, user_id):
    await _fund_bank_balance(db, user_id, Decimal("4000"))

    goal = SavingsGoal(
        user_id=user_id,
        name="Emergency Fund",
        target_amount=Decimal("10000"),
        current_amount=0,  # never updated by the UI
    )
    db.add(goal)
    await db.commit()

    goals = await list_goals(user=FakeUser(user_id), db=db)

    assert len(goals) == 1
    assert goals[0].progress_pct == Decimal("40")
    assert goals[0].current_amount == Decimal("4000")


async def test_create_goal_returns_progress_from_existing_wealth(db, user_id):
    await _fund_bank_balance(db, user_id, Decimal("2500"))

    body = SavingsGoalCreate(name="New Car", target_amount=Decimal("5000"))
    result = await create_goal(body, user=FakeUser(user_id), db=db)

    assert result.progress_pct == Decimal("50")
    assert result.current_amount == Decimal("2500")


async def test_update_goal_recomputes_progress_after_target_change(db, user_id):
    await _fund_bank_balance(db, user_id, Decimal("3000"))

    goal = SavingsGoal(user_id=user_id, name="Vacation", target_amount=Decimal("6000"), current_amount=0)
    db.add(goal)
    await db.commit()
    await db.refresh(goal)

    result = await update_goal(
        goal.id, SavingsGoalUpdate(target_amount=Decimal("3000")), user=FakeUser(user_id), db=db
    )

    assert result.progress_pct == Decimal("100")
    assert result.current_amount == Decimal("3000")
