"""B.2: the fallback identity key and the merchant/description normalisers."""

from __future__ import annotations

import random
import re
from dataclasses import dataclass
from datetime import date as Day
from decimal import Decimal
from uuid import UUID

import pytest

from app.ingest.normalize import (
    dedup_key,
    normalize_description,
    normalize_lines,
    normalize_merchant,
)

ACCOUNT = UUID("00000000-0000-0000-0000-0000000000a1")
OTHER_ACCOUNT = UUID("00000000-0000-0000-0000-0000000000a2")


@dataclass(frozen=True)
class RawLine:
    date: Day = Day(2026, 3, 10)
    amount: Decimal = Decimal("-12.50")
    description: str = "Card payment Example Shop"
    currency: str = "CHF"
    external_ref: str | None = None
    booking_date: Day | None = Day(2026, 3, 10)
    value_date: Day | None = Day(2026, 3, 11)
    original_amount: Decimal | None = None
    original_currency: str | None = None
    merchant_raw: str | None = None
    counterparty_name: str | None = None
    counterparty_iban: str | None = None
    card_last4: str | None = None
    bank_tx_code: str | None = None
    hint_kind: str | None = None
    state: str | None = None
    fx_rate: Decimal | None = None
    creditor_ref: str | None = None


def test_occurrence_keeps_identical_lines_apart() -> None:
    lines = normalize_lines(ACCOUNT, [RawLine(), RawLine(), RawLine(description="Other")])
    keys = [line.dedup_key for line in lines]
    assert None not in keys
    assert len(set(keys)) == 3
    assert keys[0] == dedup_key(
        ACCOUNT, Day(2026, 3, 10), Day(2026, 3, 11), Decimal("-12.50"), "Card payment Example Shop", 0
    )
    assert keys[1] == dedup_key(
        ACCOUNT, Day(2026, 3, 10), Day(2026, 3, 11), Decimal("-12.50"), "Card payment Example Shop", 1
    )


def test_overlapping_statement_reproduces_keys() -> None:
    other = RawLine(description="Rent", amount=Decimal("-1000"))
    march = [RawLine(), RawLine(), other]
    first = normalize_lines(ACCOUNT, march)
    again = normalize_lines(ACCOUNT, march)
    assert [x.dedup_key for x in first] == [x.dedup_key for x in again]
    # An overlapping statement that starts later still reproduces the keys of the lines it shares.
    overlap = normalize_lines(ACCOUNT, [RawLine(), RawLine(), other])
    assert {x.dedup_key for x in overlap} == {x.dedup_key for x in first}
    # A statement that begins with the second of two identical lines cannot know it is the second:
    # documented limitation, the key is the occurrence-0 key.
    partial = normalize_lines(ACCOUNT, [RawLine()])
    assert partial[0].dedup_key == first[0].dedup_key


def test_key_is_a_64_char_hex_digest() -> None:
    key = dedup_key(ACCOUNT, None, None, Decimal(0), None, 0)
    assert re.fullmatch(r"[0-9a-f]{64}", key)


def test_account_is_part_of_the_key() -> None:
    args = (Day(2026, 1, 1), None, Decimal("5"), "x", 0)
    assert dedup_key(ACCOUNT, *args) != dedup_key(OTHER_ACCOUNT, *args)


def test_amount_scale_and_zero_sign_do_not_change_key() -> None:
    a = dedup_key(ACCOUNT, None, None, Decimal("5"), "x", 0)
    assert a == dedup_key(ACCOUNT, None, None, Decimal("5.00"), "x", 0)
    assert dedup_key(ACCOUNT, None, None, Decimal("0.00"), "x", 0) == dedup_key(
        ACCOUNT, None, None, Decimal("-0.00"), "x", 0
    )
    assert a != dedup_key(ACCOUNT, None, None, Decimal("-5"), "x", 0)


def test_description_noise_does_not_change_key_but_content_does() -> None:
    base = dedup_key(ACCOUNT, None, None, Decimal("5"), "Invoice 42", 0)
    assert base == dedup_key(ACCOUNT, None, None, Decimal("5"), "  INVOICE   42 ", 0)
    assert base != dedup_key(ACCOUNT, None, None, Decimal("5"), "Invoice 43", 0)


def test_dates_and_occurrence_change_key() -> None:
    base = dedup_key(ACCOUNT, Day(2026, 1, 1), None, Decimal("5"), "x", 0)
    assert base != dedup_key(ACCOUNT, Day(2026, 1, 2), None, Decimal("5"), "x", 0)
    assert base != dedup_key(ACCOUNT, Day(2026, 1, 1), Day(2026, 1, 1), Decimal("5"), "x", 0)
    assert base != dedup_key(ACCOUNT, Day(2026, 1, 1), None, Decimal("5"), "x", 1)
    with pytest.raises(ValueError):
        dedup_key(ACCOUNT, None, None, Decimal("5"), "x", -1)


def test_separator_in_description_cannot_collide() -> None:
    a = dedup_key(ACCOUNT, None, None, Decimal("5"), "a|b", 0)
    b = dedup_key(ACCOUNT, None, None, Decimal("5"), "a", 0)
    assert a != b


def test_reference_lines_get_no_dedup_key_and_do_not_count_as_occurrences() -> None:
    lines = normalize_lines(
        ACCOUNT,
        [RawLine(external_ref="REF1"), RawLine(external_ref="NOTPROVIDED"), RawLine(external_ref=" ")],
    )
    assert lines[0].external_ref == "REF1"
    assert lines[0].dedup_key is None
    assert lines[1].external_ref is None
    assert lines[1].dedup_key == dedup_key(
        ACCOUNT, Day(2026, 3, 10), Day(2026, 3, 11), Decimal("-12.50"), "Card payment Example Shop", 0
    )
    assert lines[2].dedup_key == dedup_key(
        ACCOUNT, Day(2026, 3, 10), Day(2026, 3, 11), Decimal("-12.50"), "Card payment Example Shop", 1
    )


def test_normalize_lines_cleans_fields() -> None:
    (line,) = normalize_lines(
        ACCOUNT,
        [
            RawLine(
                currency=" chf ", amount=Decimal("-3.456"), merchant_raw="  ", card_last4=" 1234 ", state=""
            )
        ],
    )
    assert line.currency == "CHF"
    assert line.amount == Decimal("-3.46")
    assert line.merchant_raw is None
    assert line.card_last4 == "1234"
    assert line.state is None
    assert line.index == 0


def test_dedup_keys_are_unique_for_random_statements() -> None:
    rng = random.Random(7)  # noqa: S311
    raws = [
        RawLine(
            amount=Decimal(rng.randint(-5, -1)),
            description=rng.choice(["a", "b"]),
            booking_date=Day(2026, 3, rng.randint(1, 3)),
        )
        for _ in range(60)
    ]
    keys = [x.dedup_key for x in normalize_lines(ACCOUNT, raws)]
    assert len(set(keys)) == len(keys)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("COOP-4567 ZUERICH", "coop zuerich"),
        ("SumUp *Bakery Example", "bakery example"),
        ("PayPal *Some Shop 12.03.2026", "some shop"),
        ("Kartenzahlung: Example Store 10:42", "example store"),
        ("7-ELEVEN #12", "7 eleven 12"),
        ("  Mixed   CASE\tand,.punct;  ", "mixed case and punct"),
        ("Shop xxxx1234", "shop"),
        ("", ""),
        (None, ""),
        ("***", ""),
    ],
)
def test_normalize_merchant(raw: str | None, expected: str) -> None:
    assert normalize_merchant(raw) == expected


def test_normalize_merchant_is_idempotent() -> None:
    for raw in ["SumUp *Bakery 12345", "COOP-4567 ZUERICH", "x y z"]:
        once = normalize_merchant(raw)
        assert normalize_merchant(once) == once


def test_normalize_description() -> None:
    assert normalize_description("  Hello   WORLD ") == "hello world"
    assert normalize_description(None) == ""
