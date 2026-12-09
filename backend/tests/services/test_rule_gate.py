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


def test_the_exact_text_of_a_short_seller_behind_an_intermediary_passes():
    assert codes("merchant_raw", "equals", "PAYPAL *X.") == []
    assert codes("merchant_raw", "equals", "SQ *KM") == []
    # Only as an exact match of the merchant text, and never the intermediary alone.
    assert codes("merchant_raw", "contains", "PAYPAL *X.") != []
    assert codes("description", "equals", "PAYPAL *X.") != []
    assert codes("merchant_raw", "equals", "PAYPAL *") != []
    assert codes("merchant_raw", "equals", "PAYPAL") != []


def test_a_merchant_text_cut_at_two_lengths_is_one_receiver():
    assert rule_gate.same_cut("eleven hanyangdaians", "eleven hanyangdaiansan")
    assert rule_gate.same_cut("photo vault inc m", "photo vault inc me")
    assert not rule_gate.same_cut("photo vault membe", "photo vault inc m")
    assert not rule_gate.same_cut("migros", "migros bank")
    assert not rule_gate.same_cut("coop", "coopers")
    assert not rule_gate.same_cut("", "shop")


def test_cut_off_spellings_fold_the_same_way_in_any_order_and_never_when_ambiguous():
    keys = ["photo vault inc m", "photo vault inc me", "photo vault inc"]
    a = rule_gate.merge_cuts(keys)
    b = rule_gate.merge_cuts(list(reversed(keys)))
    assert a == b
    assert a["photo vault inc m"] == "photo vault inc me"
    # "metro stat" could be the start of either longer text: it stays its own receiver.
    amb = rule_gate.merge_cuts(["metro station", "metro stat", "metro statue"])
    assert amb["metro stat"] == "metro stat"
    assert rule_gate.merge_cuts(["metro stat", "metro station"])["metro stat"] == "metro station"
    assert rule_gate.merge_cuts(["?no name", "?no name longer"])["?no name"] == "?no name"


def test_padded_spaces_in_a_descriptor_do_not_hide_it_from_a_rule():
    from app.services import rules

    assert rules._text_matches("equals", "PayCo *Corner Shop", "PayCo  *Corner Shop")
    assert rules._text_matches("prefix", "PayCo *Corner", "PayCo   *Corner Shop 12")
    assert rules._text_matches("contains", "corner  shop", "PayCo *Corner Shop")
    assert not rules._text_matches("equals", "PayCo *Corner Shop", "PayCo *CornerShop")
