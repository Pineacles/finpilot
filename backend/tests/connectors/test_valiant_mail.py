"""The bank notification text parser (synthetic texts only)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

import pytest

from app.connectors.base import NotSupported, PushPayload, RawMessage
from app.connectors.valiant_mail import ValiantMail

AT = dt.datetime(2026, 3, 5, 9, 0, tzinfo=dt.UTC)
PARSER = ValiantMail()


def mail(body: str, subject: str = "Kontoinformation") -> RawMessage:
    return RawMessage(
        message_id="<m-1@example.test>",
        sender="noreply@example.test",
        subject=subject,
        body_text=body,
        received_at=AT,
    )


def test_debit_with_balance():
    event = PARSER.parse_mail(mail("Belastung von CHF 30.02 auf dem Konto main. Neuer Saldo CHF 6'170.84."))
    assert event is not None
    assert event.source == "valiant_mail"
    assert event.external_id == "<m-1@example.test>"
    assert event.event_at == AT
    assert event.amount == Decimal("-30.02")
    assert event.currency == "CHF"
    assert event.account_label == "main"
    assert event.balance_after == Decimal("6170.84")
    assert event.card_last4 is None


def test_credit_is_positive():
    event = PARSER.parse_mail(
        mail("Gutschrift von CHF 3'500.00 auf dem Konto main. Neuer Saldo CHF 9'670.84.")
    )
    assert event is not None
    assert event.amount == Decimal("3500.00")
    assert event.balance_after == Decimal("9670.84")


@pytest.mark.parametrize(
    ("body", "amount", "balance"),
    [
        (
            "Belastung   von  CHF   1 234.50\n auf dem Konto main.\nNeuer Saldo CHF 10 000.00.",
            "-1234.50",
            "10000.00",
        ),
        ("Belastung von CHF 1\u2019234.50 auf dem Konto main. Neuer Saldo CHF 99.10.", "-1234.50", "99.10"),
        ("Belastung von CHF 1.234,50 auf dem Konto main. Neuer Saldo CHF 1.000,00.", "-1234.50", "1000.00"),
        ("Belastung von 12,40 CHF auf dem Konto main. Neuer Saldo CHF 5.00.", "-12.40", "5.00"),
        ("belastung von chf 7 auf dem konto main. neuer saldo chf 3.", "-7", "3"),
    ],
)
def test_number_formats_and_whitespace(body, amount, balance):
    event = PARSER.parse_mail(mail(body))
    assert event is not None
    assert event.amount == Decimal(amount)
    assert event.balance_after == Decimal(balance)


def test_balance_is_optional_and_counterparty_line_is_read():
    event = PARSER.parse_mail(
        mail("Belastung von CHF 12.00 auf dem Konto main.\nBuchungstext: Example Shop AG")
    )
    assert event is not None
    assert event.balance_after is None
    assert event.merchant_raw == "Example Shop AG"


def test_label_with_spaces():
    event = PARSER.parse_mail(
        mail("Gutschrift von CHF 5.00 auf dem Konto Privat Spar. Neuer Saldo CHF 5.00.")
    )
    assert event is not None
    assert event.account_label == "Privat Spar"


def test_text_in_the_subject_counts():
    event = PARSER.parse_mail(mail("", subject="Belastung von CHF 5.00 auf dem Konto main."))
    assert event is not None and event.amount == Decimal("-5.00")


@pytest.mark.parametrize(
    "body",
    [
        "",
        "Guten Tag, Ihr Kontoauszug ist bereit.",
        "Belastung von CHF abc auf dem Konto main.",
        "Belastung von CHF 0.00 auf dem Konto main.",
    ],
)
def test_other_text_is_not_understood(body):
    assert PARSER.parse_mail(mail(body)) is None


def test_no_push_format():
    payload = PushPayload(source="valiant_mail", app="x", title="t", text="Belastung", posted_at=AT)
    with pytest.raises(NotSupported):
        PARSER.parse_push(payload)


def test_currency_is_none_when_not_written():
    event = PARSER.parse_mail(mail("Belastung von 12.00 auf dem Konto main."))
    assert event is not None and event.currency is None
