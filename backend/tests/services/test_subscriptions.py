"""Subscription detection: pure cases with invented merchants and amounts."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from app.services.subscriptions import Charge, detect, monthly_cost, yearly_cost

TODAY = date(2026, 12, 9)


def charge(day: date, merchant: str, amount: str, currency: str = "CHF") -> Charge:
    return Charge(day, merchant, Decimal(amount), currency)


def monthly(merchant: str, amount: str, months: list[int], day: int = 3, year: int = 2026) -> list[Charge]:
    return [charge(date(year, m, day), merchant, amount) for m in months]


def test_monthly_charge_is_found_with_costs_and_next_date() -> None:
    subs = detect(monthly("Streamly", "13.90", [8, 9, 10, 11, 12]), TODAY)
    assert len(subs) == 1
    s = subs[0]
    assert (s.frequency, s.occurrences, s.amount) == ("monthly", 5, Decimal("13.90"))
    assert s.monthly_cost == Decimal("13.90") and s.yearly_cost == Decimal("166.80")
    assert s.next_expected == date(2027, 1, 3)
    assert not s.late and not s.stopped and s.price_change is None


def test_two_charges_are_not_enough_but_two_a_year_apart_are() -> None:
    assert detect(monthly("Streamly", "9.00", [11, 12]), TODAY) == []
    yearly = [
        charge(date(2025, 12, 1), "Cloud Backup", "59.00"),
        charge(date(2026, 12, 1), "Cloud Backup", "59.00"),
    ]
    (s,) = detect(yearly, TODAY)
    assert s.frequency == "yearly" and s.monthly_cost == Decimal("4.92")


def test_quarterly_and_weekly() -> None:
    q = [charge(date(2026, m, 15), "Press Club", "30.00") for m in (3, 6, 9, 12)]
    assert [s.frequency for s in detect(q, TODAY)] == ["quarterly"]
    assert monthly_cost(Decimal("30"), "quarterly") == Decimal("10.00")
    w = [charge(date(2026, 11, 4) + timedelta(days=7 * i), "Pool Pass", "12.00") for i in range(5)]
    assert [s.frequency for s in detect(w, TODAY)] == ["weekly"]
    assert yearly_cost(Decimal("12"), "weekly") == Decimal("624.00")


def test_irregular_or_varying_spending_is_not_a_subscription() -> None:
    random_days = [
        charge(date(2026, 9, 1), "Corner Shop", "14.00"),
        charge(date(2026, 9, 9), "Corner Shop", "14.00"),
        charge(date(2026, 10, 20), "Corner Shop", "14.00"),
        charge(date(2026, 11, 2), "Corner Shop", "14.00"),
    ]
    assert detect(random_days, TODAY) == []
    varying = [
        charge(date(2026, m, 5), "Market", a) for m, a in ((9, "20"), (10, "95"), (11, "41"), (12, "180"))
    ]
    assert detect(varying, TODAY) == []


def test_income_is_never_a_subscription() -> None:
    assert detect(monthly("Employer AG", "-3000", [9, 10, 11, 12], day=25), TODAY) == []


def test_price_change_is_reported_with_the_first_new_charge() -> None:
    items = monthly("Streamly", "12.90", [6, 7, 8]) + monthly("Streamly", "15.90", [9, 10, 11, 12])
    (s,) = detect(items, TODAY)
    assert s.price_change is not None
    assert (s.price_change.previous, s.price_change.current) == (Decimal("12.90"), Decimal("15.90"))
    assert s.price_change.since == date(2026, 9, 3) and s.price_change.pct == Decimal("23.3")
    assert s.monthly_cost == Decimal("15.90")


def test_a_cent_of_rounding_is_not_a_price_change() -> None:
    items = monthly("Streamly", "9.90", [9, 10]) + monthly("Streamly", "9.95", [11, 12])
    (s,) = detect(items, TODAY)
    assert s.price_change is None


def test_an_old_price_change_is_not_news() -> None:
    items = [charge(date(2025, m, 3), "Streamly", "10.00") for m in (1, 2, 3)]
    items += [charge(date(2025, m, 3), "Streamly", "14.00") for m in (4, 5, 6, 7, 8, 9, 10, 11, 12)]
    items += monthly("Streamly", "14.00", list(range(1, 13)), year=2026)
    (s,) = detect([c for c in items if c.date <= TODAY], TODAY)
    assert s.price_change is None


def test_late_and_stopped() -> None:
    (late,) = detect(monthly("Streamly", "9.00", [8, 9, 10]), TODAY)  # next was due 3 Nov
    assert late.late and not late.stopped
    (gone,) = detect(monthly("Streamly", "9.00", [3, 4, 5]), TODAY)
    assert gone.stopped and not gone.counts


def test_plan_switch_uses_only_the_current_run() -> None:
    yearly_then_monthly = [charge(date(2025, 2, 1), "Cloud Backup", "99.00")]
    yearly_then_monthly += monthly("Cloud Backup", "9.00", [9, 10, 11, 12])
    (s,) = detect(yearly_then_monthly, TODAY)
    assert (s.frequency, s.occurrences) == ("monthly", 4)


def test_two_payments_one_day_count_once_and_currencies_stay_apart() -> None:
    items = monthly("Streamly", "5.00", [9, 10, 11, 12]) + monthly("Streamly", "4.00", [9, 10, 11, 12])
    (s,) = detect(items, TODAY)
    assert s.amount == Decimal("9.00") and s.occurrences == 4
    usd = [charge(date(2026, m, 3), "Streamly", "9.00", "USD") for m in (9, 10, 11, 12)]
    assert sorted(x.currency for x in detect(items + usd, TODAY)) == ["CHF", "USD"]


def test_merchant_names_group_without_case_or_padding() -> None:
    items = [
        charge(date(2026, 9, 3), "STREAMLY ", "9.00"),
        charge(date(2026, 10, 3), "streamly", "9.00"),
        charge(date(2026, 11, 3), " Streamly", "9.00"),
    ]
    assert len(detect(items, TODAY)) == 1
