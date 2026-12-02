"""Loan scenario ("Can I afford it?"): pure calculation, no database.

The instalment is an annuity. The consumer-credit check is an approximation of the Swiss rule
(KKG): the loan must be repayable within 36 months from free income above the living costs. It
is not the bank's decision.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

from app.core.money import ZERO, quantize_to

CREDIT_CHECK_MONTHS = 36
CENT = "0.01"


@dataclass(frozen=True, slots=True)
class Inputs:
    price: Decimal
    down_payment: Decimal
    interest_pct: Decimal  # per year
    term_months: int
    insurance_monthly: Decimal
    fuel_monthly: Decimal
    tax_yearly: Decimal
    maintenance_monthly: Decimal
    current_car_monthly: Decimal | None  # what the car it replaces costs each month


@dataclass(frozen=True, slots=True)
class Result:
    financed: Decimal
    instalment: Decimal
    total_interest: Decimal
    running_monthly: Decimal
    total_monthly: Decimal
    free_before: Decimal
    free_after: Decimal
    savings_rate_before: Decimal | None  # percent of net salary
    savings_rate_after: Decimal | None
    needed_capacity: Decimal  # financed amount / 36
    capacity_gap: Decimal  # how much monthly capacity is missing (0 when it passes)
    credit_check_passes: bool
    cash_after_down_payment: Decimal


def validate(i: Inputs) -> None:
    if i.price < 0 or i.down_payment < 0 or i.down_payment > i.price:
        raise ValueError("The down payment must be between zero and the price")
    if i.term_months < 1:
        raise ValueError("The term must be at least one month")
    if i.interest_pct < 0:
        raise ValueError("The interest rate cannot be negative")
    costs = (i.insurance_monthly, i.fuel_monthly, i.tax_yearly, i.maintenance_monthly, i.current_car_monthly)
    if any(c is not None and c < 0 for c in costs):
        raise ValueError("A cost cannot be negative")


def annuity(principal: Decimal, interest_pct: Decimal, months: int) -> Decimal:
    """Monthly instalment of an annuity loan."""
    if principal <= 0:
        return quantize_to(ZERO, CENT)
    rate = interest_pct / 100 / 12
    if rate == 0:
        return quantize_to(principal / months, CENT)
    factor = (1 + rate) ** -months
    return quantize_to(principal * rate / (1 - factor), CENT)


def total_interest(principal: Decimal, instalment: Decimal, months: int) -> Decimal:
    return quantize_to(max(instalment * months - principal, ZERO), CENT)


def _rate(free: Decimal, salary: Decimal) -> Decimal | None:
    return quantize_to(free / salary * 100, "0.1") if salary > 0 else None


def scenario(i: Inputs, *, net_salary: Decimal, spending: Decimal, cash: Decimal) -> Result:
    """Everything the page shows. `spending` is the average monthly living cost today (it already
    contains the current car, if any), `net_salary` the average net salary, `cash` the bank balance."""
    validate(i)
    financed = quantize_to(i.price - i.down_payment, CENT)
    instalment = annuity(financed, i.interest_pct, i.term_months)
    running = quantize_to(
        i.insurance_monthly + i.fuel_monthly + i.tax_yearly / 12 + i.maintenance_monthly, CENT
    )
    total_monthly = instalment + running
    replaced = i.current_car_monthly or ZERO
    free_before = quantize_to(net_salary - spending, CENT)
    free_after = quantize_to(net_salary - (spending - replaced) - total_monthly, CENT)
    needed = quantize_to(financed / CREDIT_CHECK_MONTHS, CENT)
    gap = max(needed - free_before, ZERO) if needed > 0 else ZERO
    return Result(
        financed=financed,
        instalment=instalment,
        total_interest=total_interest(financed, instalment, i.term_months),
        running_monthly=running,
        total_monthly=total_monthly,
        free_before=free_before,
        free_after=free_after,
        savings_rate_before=_rate(free_before, net_salary),
        savings_rate_after=_rate(free_after, net_salary),
        needed_capacity=needed,
        capacity_gap=quantize_to(gap, CENT),
        credit_check_passes=gap == 0,
        cash_after_down_payment=quantize_to(cash - i.down_payment, CENT),
    )
