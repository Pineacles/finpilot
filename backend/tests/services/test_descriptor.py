"""Intermediaries, the card issuer's category and money movement (`app.services.descriptor`)."""

from __future__ import annotations

import pytest

from app.services import descriptor


@pytest.mark.parametrize(
    ("text", "intermediary", "merchant"),
    [
        ("PAYPAL *STEAM GAMES", "PayPal", "STEAM GAMES"),
        ("- PAYPAL *PIXELFORGE", "PayPal", "PIXELFORGE"),
        ("PAYPAL *GOOGLE YOUTUBE", "PayPal", "Google YOUTUBE"),
        ("Google One", "Google", "One"),
        ("GOOGLE *YouTubePremium", "Google", "YouTubePremium"),
        ("SumUp *Cafe Bar", "SumUp", "Cafe Bar"),
        ("AMZN Mktp DE*AB12", "Amazon", "DE AB12"),
        ("PAYPAL *", "PayPal", ""),
        ("Migros", None, "Migros"),
        ("Googleplex Kino", None, "Googleplex Kino"),
        ("Apple Store Zuerich", None, "Apple Store Zuerich"),
        ("", None, ""),
    ],
)
def test_split_separates_the_intermediary_from_what_was_bought(text, intermediary, merchant):
    found = descriptor.split(text)
    assert (found.intermediary, found.merchant) == (intermediary, merchant)


def test_only_the_intermediary_itself_is_an_intermediary_name():
    assert descriptor.is_intermediary_name("PayPal")
    assert descriptor.is_intermediary_name(" google ")
    assert not descriptor.is_intermediary_name("Google One")
    assert not descriptor.is_intermediary_name("Steam")


def test_card_category_reads_the_brackets_at_the_end_only_when_it_is_a_known_category():
    assert descriptor.card_category("Uber, 1012 NL (Taxis)") == "taxis"
    assert descriptor.card_category("X, 1 US (Digitalprodukte,  Games)") == "digitalprodukte, games"
    assert descriptor.card_category("Versicherung XY (Muster Hans)") is None, "a person's name is no category"
    assert descriptor.card_category("(Taxis) Uber") is None
    assert descriptor.card_category("Migros Zuerich") is None
    assert descriptor.card_category(None) is None


def test_card_category_choice_takes_the_first_name_the_user_has():
    cats = {"Transport": "t", "Fuel": "f", "Gaming": "g"}
    assert descriptor.card_category_choice("Uber (Taxis)", cats) == ("t", True)
    assert descriptor.card_category_choice("Shell (Tankstellen)", cats) == ("f", True)
    assert descriptor.card_category_choice("Steam (Digitalprodukte, Games)", cats) == ("g", False)
    assert descriptor.card_category_choice("Kino (Kinos)", cats) is None, (
        "no such category: left to the chain"
    )
    assert descriptor.card_category_choice("Laden (Warenhäuser)", cats) is None, (
        "says nothing about the spending"
    )


@pytest.mark.parametrize(
    ("text", "moves"),
    [
        ("Cembra Money Bank AG", True),
        ("Ratenkauf Muster AG", False),
        ("Zahlung Money Send - Wise", True),
        ("Wise", True),
        ("Wise, London GB", True),
        ("Viseca Payment Services SA", True),
        ("Wisekey SA", False),
        ("Likewise AG", False),
        ("Bobs Burger", False),
        ("", False),
    ],
)
def test_money_movement_is_a_card_bill_or_a_remittance(text, moves):
    assert descriptor.is_money_movement(text) is moves
