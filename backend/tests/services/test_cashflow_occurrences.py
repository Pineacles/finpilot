"""Dates a recurring item is projected on. Pure."""

from datetime import date

from app.services.cashflow_forecast import occurrences

TODAY = date(2026, 12, 9)


def test_monthly_items_inside_the_horizon() -> None:
    got = occurrences(date(2026, 12, 25), "monthly", TODAY, date(2027, 3, 9))
    assert got == [date(2026, 12, 25), date(2027, 1, 25), date(2027, 2, 25)]


def test_the_31st_does_not_drift_after_a_short_month() -> None:
    got = occurrences(date(2026, 12, 31), "monthly", TODAY, date(2027, 4, 30))
    assert got == [
        date(2026, 12, 31),
        date(2027, 1, 31),
        date(2027, 2, 28),
        date(2027, 3, 31),
        date(2027, 4, 30),
    ]


def test_a_late_item_arrives_tomorrow_and_the_rhythm_goes_on() -> None:
    got = occurrences(date(2026, 12, 3), "monthly", TODAY, date(2027, 2, 9))
    assert got == [date(2026, 12, 10), date(2027, 1, 3), date(2027, 2, 3)]


def test_weekly_quarterly_and_yearly() -> None:
    assert len(occurrences(date(2026, 12, 12), "weekly", TODAY, date(2027, 3, 9))) == 13
    assert occurrences(date(2027, 1, 15), "quarterly", TODAY, date(2027, 3, 9)) == [date(2027, 1, 15)]
    assert occurrences(date(2027, 6, 1), "yearly", TODAY, date(2027, 3, 9)) == []
