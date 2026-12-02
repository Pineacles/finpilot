"""Loan scenarios: "Can I afford it?". Figures come from the owner's own data."""

from fastapi import APIRouter, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import get_current_user
from app.core.database import get_db
from app.models.user import User
from app.schemas.loans import LoanBaseline, LoanInputs, LoanResult, LoanScenarioIn, LoanScenarioOut
from app.services import baseline, loan_scenarios

router = APIRouter(prefix="/api/dashboard/loans", tags=["loans"])


@router.get("/baseline", response_model=LoanBaseline)
async def get_baseline(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Average net salary and spending over the last six complete months, and cash on bank accounts."""
    b = await baseline.compute(db, user.id)
    return LoanBaseline(net_salary=b.net_salary, spending=b.spending, cash=b.cash, months=b.months)


@router.post("/calc", response_model=LoanResult)
async def calc(body: LoanInputs, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Work out a scenario without saving it."""
    return await loan_scenarios.preview(db, user.id, body)


@router.get("", response_model=list[LoanScenarioOut])
async def list_saved(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await loan_scenarios.list_scenarios(db, user.id)


@router.post("", response_model=LoanScenarioOut)
async def create(
    body: LoanScenarioIn, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    return await loan_scenarios.create(db, user.id, body)


@router.put("/{scenario_id}", response_model=LoanScenarioOut)
async def update(
    scenario_id: str,
    body: LoanScenarioIn,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await loan_scenarios.update(db, user.id, scenario_id, body)


@router.delete("/{scenario_id}", status_code=204)
async def delete(
    scenario_id: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    await loan_scenarios.delete(db, user.id, scenario_id)
    return Response(status_code=204)
