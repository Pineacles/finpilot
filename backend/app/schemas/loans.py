from datetime import datetime
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, Field

from app.core.money import MoneyIn, MoneyOut

Rate = Annotated[Decimal, Field(ge=0, le=100, decimal_places=3)]


class LoanInputs(BaseModel):
    price: MoneyIn
    down_payment: MoneyIn = Decimal(0)
    interest_pct: Rate = Decimal(0)
    term_months: int = Field(ge=1, le=360)
    insurance_monthly: MoneyIn = Decimal(0)
    fuel_monthly: MoneyIn = Decimal(0)
    tax_yearly: MoneyIn = Decimal(0)
    maintenance_monthly: MoneyIn = Decimal(0)
    current_car_monthly: MoneyIn | None = None
    # What the owner types over the live figures; null = use the live ones.
    net_salary_monthly: MoneyIn | None = None
    spending_monthly: MoneyIn | None = None


class LoanScenarioIn(LoanInputs):
    name: str = Field(min_length=1, max_length=100)


class LoanBaseline(BaseModel):
    net_salary: MoneyOut
    spending: MoneyOut
    cash: MoneyOut
    months: int


class LoanResult(BaseModel):
    financed: MoneyOut
    instalment: MoneyOut
    total_interest: MoneyOut
    running_monthly: MoneyOut
    total_monthly: MoneyOut
    free_before: MoneyOut
    free_after: MoneyOut
    savings_rate_before: MoneyOut | None
    savings_rate_after: MoneyOut | None
    needed_capacity: MoneyOut
    capacity_gap: MoneyOut
    credit_check_passes: bool
    cash_after_down_payment: MoneyOut
    net_salary: MoneyOut  # the figures the result was computed with
    spending: MoneyOut
    cash: MoneyOut


class LoanScenarioOut(LoanScenarioIn):
    id: str
    created_at: datetime
    result: LoanResult
