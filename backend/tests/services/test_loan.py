"""Loan scenario maths: the annuity, the monthly car cost, what is left and the 36-month check."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.services import loan


def D(x: str) -> Decimal:
    return Decimal(x)


def test_annuity_known_value():
    # 30'000 at 5 % over 60 months: 566.14 a month (standard annuity table)
    assert loan.annuity(D("30000"), D("5"), 60) == D("566.14")


def test_annuity_without_interest_is_straight_division():
    assert loan.annuity(D("12000"), D("0"), 48) == D("250.00")


def test_annuity_of_nothing_is_zero():
    assert loan.annuity(D("0"), D("5"), 60) == D("0.00")


def test_total_interest_is_payments_minus_principal():
    inst = loan.annuity(D("30000"), D("5"), 60)
    assert loan.total_interest(D("30000"), inst, 60) == inst * 60 - D("30000")


def _inputs(**kw):
    base = dict(
        price=D("60000"), down_payment=D("10000"), interest_pct=D("5"), term_months=60,
        insurance_monthly=D("150"), fuel_monthly=D("200"), tax_yearly=D("600"),
        maintenance_monthly=D("100"), current_car_monthly=None,
    )  # fmt: skip
    base.update(kw)
    return loan.Inputs(**base)


def test_scenario_figures():
    r = loan.scenario(_inputs(), net_salary=D("8000"), spending=D("5000"), cash=D("20000"))
    assert r.financed == D("50000.00")
    assert r.running_monthly == D("500.00")  # 150 + 200 + 600/12 + 100
    assert r.total_monthly == r.instalment + D("500.00")
    assert r.free_before == D("3000.00")
    assert r.free_after == D("3000.00") - r.total_monthly
    assert r.savings_rate_before == D("37.5")
    assert r.savings_rate_after == (r.free_after / D("8000") * 100).quantize(D("0.1"))


def test_replaced_car_cost_is_taken_out_of_spending_after():
    plain = loan.scenario(_inputs(), net_salary=D("8000"), spending=D("5000"), cash=D("0"))
    swap = loan.scenario(
        _inputs(current_car_monthly=D("400")), net_salary=D("8000"), spending=D("5000"), cash=D("0")
    )
    assert swap.free_after == plain.free_after + D("400")
    assert swap.free_before == plain.free_before


def test_credit_check_passes_when_free_income_covers_amount_over_36_months():
    # financed 50'000 / 36 = 1388.89 needed; free income 3000 passes
    r = loan.scenario(_inputs(), net_salary=D("8000"), spending=D("5000"), cash=D("0"))
    assert r.needed_capacity == D("1388.89")
    assert r.credit_check_passes is True


def test_credit_check_fails_when_free_income_is_short():
    r = loan.scenario(_inputs(), net_salary=D("6000"), spending=D("5000"), cash=D("0"))
    assert r.credit_check_passes is False
    assert r.capacity_gap == D("388.89")


def test_no_loan_means_no_check_needed():
    r = loan.scenario(_inputs(down_payment=D("60000")), net_salary=D("1"), spending=D("5000"), cash=D("0"))
    assert r.financed == D("0.00") and r.instalment == D("0.00") and r.credit_check_passes is True


def test_savings_rate_without_salary_is_none():
    r = loan.scenario(_inputs(), net_salary=D("0"), spending=D("0"), cash=D("0"))
    assert r.savings_rate_before is None and r.savings_rate_after is None


@pytest.mark.parametrize("down", ["-1", "60001"])
def test_down_payment_must_be_between_zero_and_price(down):
    with pytest.raises(ValueError):
        loan.validate(_inputs(down_payment=D(down)))


def test_term_must_be_positive():
    with pytest.raises(ValueError):
        loan.validate(_inputs(term_months=0))
