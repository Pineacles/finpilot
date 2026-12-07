"""The strict rule gate: payment channels and merchant lists are never a rule, receivers are keyed
without channel wording. Pure functions, no database."""

from __future__ import annotations

import pytest

from app.services import rule_gate


def codes(field: str, kind: str, pattern: str) -> list[str]:
    return [p.code for p in rule_gate.pattern_problems(field, kind, pattern)]


@pytest.mark.parametrize(
    "pattern",
    [
        "TWINT",
        "twint",
        "Apple Pay",
        "Google Pay",
        "Kartenzahlung",
        "Debit",
        "Debit Mastercard",
        "Maestro",
        "SEPA",
        "eBanking",
        "E-Banking",
        "LSV",
        "Zahlung",
        "Einkauf",
        "Zahlung Einkauf",
        "TWINT Belastung",
        "Kartenzahlung Debit",
        "Lastschrift",
        "Dauerauftrag",
        "PayPal",
    ],
)
@pytest.mark.parametrize("field", ["description", "merchant_raw", "counterparty_name"])
def test_a_payment_channel_alone_is_never_a_rule(field: str, pattern: str) -> None:
    assert codes(field, "contains", pattern) == ["channel_only"]
    assert codes(field, "equals", pattern) == ["channel_only"]


@pytest.mark.parametrize(
    "pattern", ["Swisslos", "TWINT Swisslos", "Kartenzahlung Migros", "Apple Pay Spotify"]
)
def test_a_merchant_name_passes_even_with_channel_wording(pattern: str) -> None:
    assert codes("description", "contains", pattern) == []


def test_a_list_of_merchants_is_refused() -> None:
    assert codes("description", "contains", "netflix|spotify") == ["pipe_list"]
    assert codes("counterparty_name", "regex", "netflix|spotify") == ["pipe_list"]


def test_digits_symbols_and_tiny_patterns_do_not_name_a_merchant() -> None:
    assert codes("description", "contains", "12345") == ["too_short"]
    assert codes("description", "contains", "ab") == ["too_short"]
    assert codes("description", "regex", ".*") == ["regex_too_broad"]


def test_an_iban_rule_needs_a_whole_iban() -> None:
    assert codes("counterparty_iban", "equals", "CH93") == ["not_an_iban"]
    assert codes("counterparty_iban", "equals", "CH93 0076 2011 6238 5295 7") == []


def test_the_receiver_key_ignores_channel_wording_digits_and_case() -> None:
    a = rule_gate.counterparty_key("TWINT Belastung Swisslos 12.03.26")
    b = rule_gate.counterparty_key(None, "Zahlung - SWISSLOS 05.01.2026 14:20")
    assert a == b == "swisslos"
    assert rule_gate.counterparty_key("Migros Bank") != rule_gate.counterparty_key("Migros")
    assert rule_gate.counterparty_key("TWINT", "Kartenzahlung") == ""
