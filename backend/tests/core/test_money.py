"""core.money: Decimal-only money helpers."""

from __future__ import annotations

import json
from decimal import Decimal

import pytest
from pydantic import BaseModel, ValidationError

from app.core.money import (
    MoneyIn,
    MoneyOut,
    convert,
    money_sum,
    parse_amount,
    quantum,
    to_money,
)


@pytest.mark.parametrize(
    ("text", "kwargs", "expected"),
    [
        ("1'234.50", {}, Decimal("1234.50")),
        ("1\u2019234.50", {}, Decimal("1234.50")),
        ("1 234,50", {"decimal_sep": ","}, Decimal("1234.50")),
        ("1.234,50", {"decimal_sep": ","}, Decimal("1234.50")),
        ("-12.00", {}, Decimal("-12.00")),
        ("(12.00)", {}, Decimal("-12.00")),
        ("12.00-", {}, Decimal("-12.00")),
        ("CHF 3'500.00", {}, Decimal("3500.00")),
        ("3'500.00 CHF", {}, Decimal("3500.00")),
        ("+50", {}, Decimal("50")),
    ],
)
def test_parse_swiss_formats(text, kwargs, expected):
    assert parse_amount(text, **kwargs) == expected


@pytest.mark.parametrize("text", ["", "abc", "1.2.3", "NaN", "Infinity"])
def test_parse_amount_rejects_garbage(text):
    with pytest.raises(ValueError):
        parse_amount(text)


def test_to_money_rejects_float():
    with pytest.raises(TypeError):
        to_money(0.1)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        to_money(True)  # type: ignore[arg-type]
    assert to_money("0.1") == Decimal("0.10")
    assert to_money(3) == Decimal("3.00")


def test_to_money_rejects_non_finite():
    with pytest.raises(ValueError):
        to_money(Decimal("NaN"))


def test_round_half_up():
    assert to_money(Decimal("0.125")) == Decimal("0.13")
    assert to_money(Decimal("0.135")) == Decimal("0.14")
    assert to_money(Decimal("-0.125")) == Decimal("-0.13")
    assert to_money("2.5", "JPY") == Decimal("3")
    assert convert(Decimal("10"), Decimal("0.8765"), "EUR") == Decimal("8.77")


def test_quantum_by_currency():
    assert quantum("CHF") == Decimal("0.01")
    assert quantum("jpy") == Decimal(1)
    assert quantum("KWD") == Decimal("0.001")


def test_money_sum_is_exact():
    assert money_sum([Decimal("0.10")] * 3) == Decimal("0.30")
    assert money_sum([]) == Decimal(0)


class _Model(BaseModel):
    amount: MoneyIn
    total: MoneyOut


def test_money_out_serializes_number():
    model = _Model(amount="12.345", total=Decimal("1234.50"))
    payload = json.loads(model.model_dump_json())
    assert payload == {"amount": "12.35", "total": 1234.5}
    assert isinstance(payload["total"], float)
    # Python-mode dumps keep the exact Decimal.
    assert model.model_dump()["total"] == Decimal("1234.50")


def test_money_in_accepts_numbers_and_strings_and_rounds_to_the_column_scale():
    assert _Model(amount=0.1, total=0).amount == Decimal("0.10")
    assert _Model(amount=5, total=0).amount == Decimal("5.00")


@pytest.mark.parametrize("bad", ["abc", "NaN", "Infinity", True, 10**13])
def test_money_in_rejects_bad_values(bad):
    with pytest.raises(ValidationError):
        _Model(amount=bad, total=0)


@pytest.mark.parametrize(
    ("raw", "expected"), [("usd", "USD"), (" chf ", "CHF"), ("EUR", "EUR"), ("jpy", "JPY")]
)
def test_normalize_iso_currency_accepts_codes(raw, expected):
    from app.core.money import normalize_iso_currency

    assert normalize_iso_currency(raw) == expected


@pytest.mark.parametrize("raw", ["", "US", "USDX", "ZZZ", "GBp ", "12A", "dollars", "XXX"])
def test_normalize_iso_currency_rejects_non_codes(raw):
    from app.core.money import normalize_iso_currency

    with pytest.raises(ValueError):
        normalize_iso_currency(raw)
