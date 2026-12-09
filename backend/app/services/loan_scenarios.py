"""Saved loan scenarios: user-scoped storage, and the result computed from live figures."""

from __future__ import annotations

from dataclasses import asdict

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Unprocessable
from app.models.planning import LoanScenario
from app.schemas.loans import LoanInputs, LoanResult, LoanScenarioIn, LoanScenarioOut
from app.services import baseline as baseline_service
from app.services import loan
from app.services.ownership import get_owned

_COLUMNS = (
    "price", "down_payment", "interest_pct", "term_months", "insurance_monthly", "fuel_monthly",
    "tax_yearly", "maintenance_monthly", "current_car_monthly", "net_salary_monthly", "spending_monthly",
)  # fmt: skip


def _inputs(src: LoanInputs | LoanScenario) -> loan.Inputs:
    return loan.Inputs(
        price=src.price,
        down_payment=src.down_payment,
        interest_pct=src.interest_pct,
        term_months=src.term_months,
        insurance_monthly=src.insurance_monthly,
        fuel_monthly=src.fuel_monthly,
        tax_yearly=src.tax_yearly,
        maintenance_monthly=src.maintenance_monthly,
        current_car_monthly=src.current_car_monthly,
    )


def calculate(src: LoanInputs | LoanScenario, live: baseline_service.Baseline) -> LoanResult:
    salary = src.net_salary_monthly if src.net_salary_monthly is not None else live.net_salary
    spending = src.spending_monthly if src.spending_monthly is not None else live.spending
    try:
        result = loan.scenario(_inputs(src), net_salary=salary, spending=spending, cash=live.cash)
    except ValueError as exc:
        raise Unprocessable(str(exc)) from exc
    return LoanResult(**asdict(result), net_salary=salary, spending=spending, cash=live.cash)


def _out(row: LoanScenario, live: baseline_service.Baseline) -> LoanScenarioOut:
    return LoanScenarioOut(
        id=row.id,
        name=row.name,
        created_at=row.created_at,
        result=calculate(row, live),
        **{c: getattr(row, c) for c in _COLUMNS},
    )


async def list_scenarios(db: AsyncSession, user_id: str) -> list[LoanScenarioOut]:
    rows = (
        (
            await db.execute(
                select(LoanScenario)
                .where(LoanScenario.user_id == user_id)
                .order_by(LoanScenario.created_at, LoanScenario.id)
            )
        )
        .scalars()
        .all()
    )
    live = await baseline_service.compute(db, user_id)
    return [_out(r, live) for r in rows]


async def _apply(row: LoanScenario, body: LoanScenarioIn) -> None:
    try:
        loan.validate(_inputs(body))
    except ValueError as exc:
        raise Unprocessable(str(exc)) from exc
    row.name = body.name.strip()
    for c in _COLUMNS:
        setattr(row, c, getattr(body, c))


async def add(db: AsyncSession, user_id: str, body: LoanScenarioIn) -> LoanScenario:
    """Add the scenario and flush; the caller commits."""
    row = LoanScenario(user_id=user_id)
    await _apply(row, body)
    db.add(row)
    await db.flush()
    return row


async def view(db: AsyncSession, user_id: str, row: LoanScenario) -> LoanScenarioOut:
    return _out(row, await baseline_service.compute(db, user_id))


async def create(db: AsyncSession, user_id: str, body: LoanScenarioIn) -> LoanScenarioOut:
    row = await add(db, user_id, body)
    await db.commit()
    await db.refresh(row)
    return _out(row, await baseline_service.compute(db, user_id))


async def update(db: AsyncSession, user_id: str, scenario_id: str, body: LoanScenarioIn) -> LoanScenarioOut:
    row = await get_owned(db, LoanScenario, user_id, scenario_id)
    await _apply(row, body)
    await db.commit()
    return _out(row, await baseline_service.compute(db, user_id))


async def delete(db: AsyncSession, user_id: str, scenario_id: str) -> None:
    row = await get_owned(db, LoanScenario, user_id, scenario_id)
    await db.delete(row)
    await db.commit()


async def preview(db: AsyncSession, user_id: str, body: LoanInputs) -> LoanResult:
    return calculate(body, await baseline_service.compute(db, user_id))
