"""Agent API: loan and purchase scenarios ("Can I afford it?")."""

from fastapi import APIRouter, status

from app.api.endpoints.agent._common import Db, Paging, Read, Write
from app.schemas.agent import AgentLoanResult, AgentLoanScenario, LoanScenarioWrite, Page
from app.schemas.loans import LoanInputs, LoanScenarioIn
from app.services.agent import loan_ops
from app.services.agent.idempotency import run_once
from app.services.agent.paging import slice_page

router = APIRouter(tags=["agent-loans"])


@router.get("/loans", response_model=Page[AgentLoanScenario], summary="Saved loan and purchase scenarios")
async def list_loans(ctx: Read, db: Db, page: Paging) -> Page[AgentLoanScenario]:
    """Saved scenarios oldest first, each worked out again from the live figures (average net salary and
    spending of the last six complete months, cash on bank accounts), see `result`."""
    return slice_page(await loan_ops.list_all(db, ctx.user_id), page.limit, page.offset)


@router.post(
    "/loans/calculate", response_model=AgentLoanResult, summary="Work out a scenario (saves nothing)"
)
async def calculate_loan(body: LoanInputs, ctx: Read, db: Db) -> AgentLoanResult:
    """The instalment (annuity), total interest, running costs, free cash flow before and after, and the
    consumer-credit check, as the dashboard shows them, plus the instalment and the total monthly cost as a
    share of average net salary and of free cash flow (null when that base is not above zero) and the total
    cost over the term. `net_salary_monthly` and `spending_monthly` override the live figures. There is no
    fee field: put one-off fees into `price`, running costs into the monthly fields. Changes nothing."""
    return await loan_ops.calculate(db, ctx.user_id, body)


@router.post(
    "/loans",
    response_model=LoanScenarioWrite,
    status_code=status.HTTP_201_CREATED,
    summary="Save a loan scenario",
)
async def save_loan(body: LoanScenarioIn, ctx: Write, db: Db) -> dict[str, object]:
    """Save the inputs under a `name` (the results are recalculated on every read). Audited; returns an
    `undo_token` that deletes it again while it is as saved; honours `Idempotency-Key`."""
    return await run_once(db, ctx, ctx.fingerprint(body), lambda: loan_ops.save(db, ctx.actor, body))
