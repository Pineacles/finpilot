"""Agent reads and writes on loan and purchase scenarios (the dashboard's "Can I afford it?" page).

The figures come from `services.loan_scenarios` (annuity, running costs, the six-month averages of
salary and spending). This module adds what an adviser compares them with: the payment as a share of
income and of free cash flow, and the total cost over the term. Saving a scenario is audited and
undoable (undo deletes it while it is as saved). The scenario model has no fee column: one-off fees
belong in `price` or `down_payment`, running costs in the monthly fields.
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.money import quantize_to
from app.models.planning import LoanScenario
from app.schemas.agent import AgentLoanResult, AgentLoanScenario, LoanScenarioWrite
from app.schemas.loans import LoanInputs, LoanResult, LoanScenarioIn, LoanScenarioOut
from app.services import audit, loan_scenarios
from app.services.actor import Actor
from app.services.agent import undo
from app.services.user_time import get_base_currency


def _share(part: Decimal, base: Decimal) -> Decimal | None:
    return quantize_to(part / base * 100, "0.1") if base > 0 else None


def extend(result: LoanResult, src: LoanInputs | LoanScenario, currency: str) -> AgentLoanResult:
    to_lender = quantize_to(src.price + result.total_interest, "0.01")
    return AgentLoanResult(
        **result.model_dump(),
        currency=currency,
        price=src.price,
        total_paid_to_lender=to_lender,
        total_cost_with_running=quantize_to(to_lender + result.running_monthly * src.term_months, "0.01"),
        instalment_share_of_income_pct=_share(result.instalment, result.net_salary),
        total_monthly_share_of_income_pct=_share(result.total_monthly, result.net_salary),
        instalment_share_of_free_cash_flow_pct=_share(result.instalment, result.free_before),
        total_monthly_share_of_free_cash_flow_pct=_share(result.total_monthly, result.free_before),
    )


def scenario_view(out: LoanScenarioOut, currency: str) -> AgentLoanScenario:
    data = out.model_dump(exclude={"result"})
    return AgentLoanScenario(**data, result=extend(out.result, out, currency))


async def calculate(db: AsyncSession, user_id: str, body: LoanInputs) -> AgentLoanResult:
    result = await loan_scenarios.preview(db, user_id, body)
    return extend(result, body, await get_base_currency(db, user_id))


async def list_all(db: AsyncSession, user_id: str) -> list[AgentLoanScenario]:
    currency = await get_base_currency(db, user_id)
    return [scenario_view(s, currency) for s in await loan_scenarios.list_scenarios(db, user_id)]


async def save(db: AsyncSession, actor: Actor, body: LoanScenarioIn) -> LoanScenarioWrite:
    row = await loan_scenarios.add(db, actor.user_id, body)
    await db.refresh(row)
    state = undo.state_of(undo.LOAN, row)
    await audit.record_for_actor(
        db, actor, "loan.create", entity_type="loan_scenario", entity_id=row.id, after=state
    )
    token = await undo.record(db, actor, "loan.create", [undo.entry(undo.LOAN, row.id, None, state)])
    view = scenario_view(
        await loan_scenarios.view(db, actor.user_id, row), await get_base_currency(db, actor.user_id)
    )
    return LoanScenarioWrite(**view.model_dump(), undo_token=token)
