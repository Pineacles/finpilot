"""The card notification pattern table. Wording is a guess until the owner supplies samples, so the
table is data: every pattern lists examples and this file checks them all (synthetic texts only)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from app.connectors import viseca_notification as vn
from app.connectors.base import NotificationIgnored, PushPayload, RawMessage
from app.connectors.viseca_notification import PATTERNS, VisecaNotification, match_text

AT = dt.datetime(2026, 3, 5, 9, 0, tzinfo=dt.UTC)
PARSER = VisecaNotification()


def push(text: str, title: str = "", event_id: str | None = None) -> PushPayload:
    return PushPayload(
        source="viseca_push", app="com.example.cards", title=title, text=text, posted_at=AT, event_id=event_id
    )


def test_pattern_names_are_unique_and_have_examples():
    assert len({p.name for p in PATTERNS}) == len(PATTERNS)
    assert all(p.examples for p in PATTERNS)


@pytest.mark.parametrize(
    ("pattern", "example"),
    [(p, e) for p in PATTERNS for e in p.examples],
    ids=lambda v: v if isinstance(v, str) else v.name,
)
def test_every_example_parses_to_its_own_pattern(pattern, example):
    found = match_text(example)
    assert found is not None
    assert found.pattern == pattern.name
    assert found.kind == pattern.kind
    assert found.amount > 0
    assert found.merchant


def test_purchase_is_money_out_with_merchant_and_card():
    event = PARSER.parse_push(
        push("Kartenzahlung: CHF 23.50 bei Example Kiosk mit Karte •••• 1234", event_id="e1")
    )
    assert event is not None
    assert (event.source, event.external_id, event.event_at) == ("viseca_push", "e1", AT)
    assert event.amount == Decimal("-23.50")
    assert event.currency == "CHF"
    assert event.merchant_raw == "Example Kiosk"
    assert event.card_last4 == "1234"


def test_refund_is_money_in():
    event = PARSER.parse_push(push("Refund of CHF 12.00 from Example Shop"))
    assert event is not None
    assert event.amount == Decimal("12.00")
    assert event.merchant_raw == "Example Shop"


def test_title_and_text_are_read_together():
    event = PARSER.parse_push(push("CHF 8.90 bei Example Kiosk", title="Kartenzahlung"))
    assert event is not None and event.amount == Decimal("-8.90")


@pytest.mark.parametrize(
    "text",
    [
        "Transaktion abgelehnt: CHF 23.50 bei Example Kiosk",
        "Your payment of CHF 5.00 at Example Cafe was declined",
        "Zahlung CHF 5.00 nicht genehmigt",
    ],
)
def test_declined_is_ignored_not_a_row(text):
    with pytest.raises(NotificationIgnored):
        PARSER.parse_push(push(text))


@pytest.mark.parametrize(
    ("text", "last4"),
    [
        ("Card payment: CHF 5.00 at Example Kiosk, card ending in 4321", "4321"),
        ("Kartenzahlung CHF 5.00 bei Example Kiosk Karte *4321", "4321"),
        ("Kartenzahlung CHF 5.00 bei Example Kiosk Visa 4321", "4321"),
        ("Kartenzahlung CHF 5.00 bei Example Kiosk ••••4321", "4321"),
        ("Kartenzahlung CHF 2000.00 bei Example Kiosk", None),
        ("Card payment: CHF 2000.00 at Example Kiosk", None),
    ],
)
def test_card_digits_are_found_but_amounts_are_not_mistaken_for_them(text, last4):
    found = match_text(text)
    assert found is not None
    assert found.card_last4 == last4
    assert found.merchant == "Example Kiosk"


def test_amount_formats_and_currency_position():
    assert match_text("Kartenzahlung: CHF 1'234.50 bei X").amount == Decimal("1234.50")  # type: ignore[union-attr]
    assert match_text("Kartenzahlung: 1.234,50 EUR bei X").amount == Decimal("1234.50")  # type: ignore[union-attr]
    found = match_text("Kartenzahlung: 12,40 EUR bei X")
    assert found is not None and found.currency == "EUR"


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Willkommen in der App",
        "Kartenzahlung bei Example Kiosk",
        "Kartenzahlung: 23.50 bei Example Kiosk",
        "Kartenzahlung: CHF 0.00 bei X",
    ],
)
def test_unknown_wording_is_never_guessed(text):
    assert PARSER.parse_push(push(text)) is None


def test_event_id_defaults_to_a_content_hash_that_repeats_for_a_retry():
    a = PARSER.parse_push(push("Kartenzahlung: CHF 5.00 bei X"))
    b = PARSER.parse_push(push("Kartenzahlung: CHF 5.00 bei X"))
    other = PARSER.parse_push(push("Kartenzahlung: CHF 6.00 bei X"))
    assert a is not None and b is not None and other is not None
    assert a.external_id == b.external_id != other.external_id
    assert a.external_id.startswith("h:")


def test_mail_parser_uses_the_same_table():
    msg = RawMessage(
        message_id="<c-1>",
        sender="x@example.test",
        subject="Kartenzahlung",
        body_text="CHF 5.00 bei Example Kiosk",
        received_at=AT,
    )
    event = PARSER.parse_mail(msg)
    assert event is not None
    assert (event.source, event.external_id, event.amount) == ("viseca_mail", "<c-1>", Decimal("-5.00"))


def test_adding_a_wording_is_a_data_change():
    text = "Ausgabe 12.50 CHF // Example Kiosk"
    assert match_text(text) is None
    extra = vn.NotificationPattern(
        "de_expense_slashes", "purchase", r"\bAusgabe\s+{AMOUNT}\s*//\s*{MERCHANT}", (text,)
    )
    found = match_text(text, (*PATTERNS, extra))
    assert found is not None and found.pattern == "de_expense_slashes"
    assert found.amount == Decimal("12.50") and found.merchant == "Example Kiosk"


def test_viseca_one_app_wording_with_spaced_bullets():
    event = PARSER.parse_push(
        push(
            "Example Grocer charged CHF 23.15 to your Mastercard • • • • 1234.",
            title="Transaction successful",
        )
    )
    assert event is not None
    assert event.amount == Decimal("-23.15")
    assert event.currency == "CHF"
    assert event.merchant_raw == "Example Grocer"
    assert event.card_last4 == "1234"


def test_spaced_bullets_are_read_as_the_card_in_every_pattern():
    found = match_text("Kartenzahlung: CHF 8.90 bei Example Kiosk mit Karte • • • • 4321")
    assert found is not None and found.card_last4 == "4321" and found.merchant == "Example Kiosk"
