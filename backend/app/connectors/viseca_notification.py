"""Card notifications of the Viseca "one" app (live connector: phone push and mail).

The exact wording of the app is not confirmed yet: the patterns below cover plausible German and
English wordings and are DATA. Whatever does not match is never guessed: the caller stores the
text as `unparsed` for review, and `reparse` runs the stored text again after a pattern is added.

Adding a wording is a data change plus a test:

1. Append a `NotificationPattern` to `PATTERNS` with a regex built from the fragments
   `{AMOUNT}` (currency before or after the number, any common number format), `{MERCHANT}`
   (the rest of the line, trailing full stop and date clause removed) or `{MERCHANT_INLINE}`
   (a merchant followed by more words or a comma), optionally `{AMOUNT2}` (a second amount in
   parentheses right after the first: the same payment in the card's currency), and at least one
   `examples` string.
2. `tests/connectors/test_viseca_notification.py` checks every example of every pattern
   automatically (it must parse to that pattern's kind and name), so a new pattern needs no new
   test code unless it is unusual.

Kinds: `purchase` (money out), `refund` (money in), `declined` (recognised, never a ledger row).
The card's last four digits are read from a separate table (`CARD_PATTERNS`) so any pattern can
carry them. Declined markers (`DECLINED_MARKERS`) win over every other pattern. The currency must
be written in the text: it is never assumed.

Pure: no database, no clock, no network, never logs amounts or merchants.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import re
from dataclasses import dataclass
from decimal import Decimal
from typing import ClassVar, Literal

from app.connectors._notification import NUMBER, collapse, parse_number
from app.connectors.base import (
    CARD_POLICY,
    AccountKind,
    LiveEvent,
    MatchPolicy,
    NotificationIgnored,
    PushPayload,
    RawMessage,
)

PUSH_SOURCE = "viseca_push"
MAIL_SOURCE = "viseca_mail"
MERCHANT_MAX = 255

Kind = Literal["purchase", "refund"]

_CUR = r"[A-Za-z]{3}"
# Currency before or after the number: `CHF 23.50`, `23.50 CHF`.
AMOUNT_FRAGMENT = rf"(?:(?P<cur1>{_CUR})\s*(?P<amt1>{NUMBER})|(?P<amt2>{NUMBER})\s*(?P<cur2>{_CUR}))"
# A second amount in parentheses after the first: `EUR 20.00 (CHF 19.40)`, `EUR 20.00 (entspricht CHF 19.40)`.
# Some issuers state the booked amount in the card's currency next to the foreign one.
_CONVERTED_WORDS = (
    r"(?:entspricht|umgerechnet|ca\.?|=|~|equals|equivalent\s+to|converted(?:\s+to)?|approx\.?)?"
)
SECOND_AMOUNT_FRAGMENT = rf"\(\s*{_CONVERTED_WORDS}\s*(?:(?P<cur3>{_CUR})\s*(?P<amt3>{NUMBER})|(?P<amt4>{NUMBER})\s*(?P<cur4>{_CUR}))\s*\)"
# The rest of the line up to a full stop or a date clause (`am 12.11.2026 um 14:03`).
MERCHANT_FRAGMENT = (
    r"(?P<merchant>[^\n]+?)"
    r"(?:\s+(?:am|on)\s+\d{1,2}[./]\d{1,2}[./]\d{2,4}(?:\s+(?:um|at)?\s*\d{1,2}:\d{2})?)?"
    r"\s*[.!]?\s*(?=\n|$)"
)
# A merchant followed by more words on the same line (`... bezahlt`) or by a comma.
MERCHANT_INLINE_FRAGMENT = r"(?P<merchant>[^\n,;]+?)"

# German and English markers of a refused payment. Checked first.
DECLINED_MARKERS = re.compile(
    r"\b(?:abgelehnt|nicht\s+genehmigt|verweigert|declined|rejected|denied|not\s+approved)\b",
    re.IGNORECASE,
)

# The card the notification names: `Karte ... 1234`, `card ending in 1234`, `Visa *1234`.
CARD_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:(?:mit|with|using)\s+(?:der\s+|your\s+)?)?(?:Kreditkarte|Karte|card|Visa|Mastercard)\b"
        r"(?:\s+(?:ending\s+in|ending|endet\s+auf|endend\s+auf|Nr\.?|No\.?|number))?"
        r"(?:\s*[:#•*xX·…-])*\s*(?P<last4>\d{4})(?!\d)(?![.,']\d)",
        re.IGNORECASE,
    ),
    re.compile(r"(?<!\w)(?:[•*xX·…]\s?){2,}(?P<last4>\d{4})(?!\d)(?![.,']\d)"),
)


@dataclass(frozen=True, slots=True)
class NotificationPattern:
    """One recognised wording. `regex` may use `{AMOUNT}`, `{MERCHANT}` and `{MERCHANT_INLINE}`."""

    name: str
    kind: Kind
    regex: str
    examples: tuple[str, ...]

    def compile(self) -> re.Pattern[str]:
        return re.compile(
            self.regex.replace("{AMOUNT2}", SECOND_AMOUNT_FRAGMENT)
            .replace("{AMOUNT}", AMOUNT_FRAGMENT)
            .replace("{MERCHANT_INLINE}", MERCHANT_INLINE_FRAGMENT)
            .replace("{MERCHANT}", MERCHANT_FRAGMENT),
            re.IGNORECASE | re.MULTILINE,
        )


_PAY_DE = r"(?:Kartenzahlung|Zahlung|Transaktion|Einkauf|Belastung)"
_PAY_EN = r"(?:Card\s+payment|Payment|Purchase|Transaction|Charge)"

PATTERNS: tuple[NotificationPattern, ...] = (
    # The wording of the Viseca "one" app (English): title "Transaction successful", body
    # "<merchant> charged CHF 23.15 to your Mastercard \u2022 \u2022 \u2022 \u2022 3303." The bullets are separated by spaces.
    NotificationPattern(
        "en_charged_to_card",
        "purchase",
        r"^{MERCHANT_INLINE}\s+charged\s+{AMOUNT}\s+to\s+your\b",
        (
            "Transaction successful\nExample Grocer charged CHF 23.15 to your Mastercard \u2022 \u2022 \u2022 \u2022 1234.",
            "Example Shop charged EUR 20.00 to your Visa \u2022 \u2022 \u2022 \u2022 9876.",
        ),
    ),
    NotificationPattern(
        "de_you_paid_converted",
        "purchase",
        r"\b(?:Sie\s+haben|Du\s+hast)\s+{AMOUNT}\s*{AMOUNT2}\s+(?:bei|an|in)\s+{MERCHANT_INLINE}\s+bezahlt\b",
        (
            "Sie haben EUR 20.00 (CHF 19.40) bei Example Bakery bezahlt.",
            "Sie haben EUR 20.00 (entspricht CHF 19.40) bei Example Bakery bezahlt.",
        ),
    ),
    NotificationPattern(
        "de_payment_at_converted",
        "purchase",
        rf"\b{_PAY_DE}(?:\s+(?:über|von))?\s*[:\-]?\s*{{AMOUNT}}\s*{{AMOUNT2}}\s+(?:bei|an|in|für)\s+{{MERCHANT}}",
        (
            "Kartenzahlung: EUR 20.00 (CHF 19.40) bei Example Kiosk",
            "Zahlung von 20,00 EUR (umgerechnet 19,40 CHF) bei Example Garage am 12.11.2026 um 14:03",
        ),
    ),
    NotificationPattern(
        "de_refund_converted",
        "refund",
        r"\b(?:Rückerstattung|Rueckerstattung|Rückzahlung|Erstattung|Gutschrift)(?:\s+(?:über|von))?\s*[:\-]?\s*"
        r"{AMOUNT}\s*{AMOUNT2}\s+(?:von|durch|bei|aus)\s+{MERCHANT}",
        ("Rückerstattung von EUR 12.00 (CHF 11.60) von Example Shop",),
    ),
    NotificationPattern(
        "en_you_paid_converted",
        "purchase",
        r"\bYou\s+(?:paid|spent)\s+{AMOUNT}\s*{AMOUNT2}\s+(?:at|to|in)\s+{MERCHANT}",
        (
            "You paid EUR 20.00 (CHF 19.40) at Example Bakery",
            "You paid EUR 20.00 (equivalent to CHF 19.40) at Example Bakery",
        ),
    ),
    NotificationPattern(
        "en_payment_at_converted",
        "purchase",
        rf"\b{_PAY_EN}(?:\s+of)?\s*[:\-]?\s*{{AMOUNT}}\s*{{AMOUNT2}}\s+(?:at|to|in|with)\s+{{MERCHANT}}",
        (
            "Card payment: EUR 20.00 (CHF 19.40) at Example Kiosk",
            "Payment of EUR 7.00 (approx. CHF 6.80) at Example Cafe on 12.11.2026 at 09:15",
        ),
    ),
    NotificationPattern(
        "en_refund_converted",
        "refund",
        r"\b(?:Refund|Credit)(?:\s+of)?\s*[:\-]?\s*{AMOUNT}\s*{AMOUNT2}\s+(?:from|at|by)\s+{MERCHANT}",
        ("Refund of EUR 12.00 (CHF 11.60) from Example Shop",),
    ),
    NotificationPattern(
        "de_you_paid",
        "purchase",
        r"\b(?:Sie\s+haben|Du\s+hast)\s+{AMOUNT}\s+(?:bei|an|in)\s+{MERCHANT_INLINE}\s+bezahlt\b",
        ("Sie haben CHF 23.50 bei Example Bakery bezahlt.",),
    ),
    NotificationPattern(
        "de_payment_at",
        "purchase",
        rf"\b{_PAY_DE}(?:\s+(?:über|von))?\s*[:\-]?\s*{{AMOUNT}}\s+(?:bei|an|in|für)\s+{{MERCHANT}}",
        (
            "Kartenzahlung: CHF 23.50 bei Example Kiosk",
            "Zahlung von CHF 1'234.50 bei Example Garage am 12.11.2026 um 14:03",
            "Transaktion über 12,40 CHF bei Example Cafe mit Karte 1234",
        ),
    ),
    NotificationPattern(
        "de_merchant_first",
        "purchase",
        rf"\b(?:Neue\s+)?{_PAY_DE}\s*[:\-]\s*{{MERCHANT_INLINE}}\s*[,;]\s*{{AMOUNT}}\s*$",
        ("Neue Transaktion: Example Kiosk, CHF 8.90",),
    ),
    NotificationPattern(
        "de_refund",
        "refund",
        r"\b(?:Rückerstattung|Rueckerstattung|Rückzahlung|Erstattung|Gutschrift)(?:\s+(?:über|von))?\s*[:\-]?\s*"
        r"{AMOUNT}\s+(?:von|durch|bei|aus)\s+{MERCHANT}",
        ("Rückerstattung von CHF 12.00 von Example Shop",),
    ),
    NotificationPattern(
        "en_you_paid",
        "purchase",
        r"\bYou\s+(?:paid|spent)\s+{AMOUNT}\s+(?:at|to|in)\s+{MERCHANT}",
        ("You paid CHF 23.50 at Example Bakery",),
    ),
    NotificationPattern(
        "en_payment_at",
        "purchase",
        rf"\b{_PAY_EN}(?:\s+of)?\s*[:\-]?\s*{{AMOUNT}}\s+(?:at|to|in|with)\s+{{MERCHANT}}",
        (
            "Card payment: CHF 23.50 at Example Kiosk",
            "Payment of CHF 7.00 at Example Cafe on 12.11.2026 at 09:15",
        ),
    ),
    NotificationPattern(
        "en_merchant_first",
        "purchase",
        rf"\b(?:New\s+)?{_PAY_EN}\s*[:\-]\s*{{MERCHANT_INLINE}}\s*[,;]\s*{{AMOUNT}}\s*$",
        ("New transaction: Example Kiosk, CHF 8.90",),
    ),
    NotificationPattern(
        "en_refund",
        "refund",
        r"\b(?:Refund|Credit)(?:\s+of)?\s*[:\-]?\s*{AMOUNT}\s+(?:from|at|by)\s+{MERCHANT}",
        ("Refund of CHF 12.00 from Example Shop",),
    ),
)

_COMPILED = tuple((p, p.compile()) for p in PATTERNS)
_ANY_AMOUNT = re.compile(AMOUNT_FRAGMENT, re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class CardNotification:
    """What the pattern table understood of one notification text."""

    pattern: str
    kind: Kind
    amount: Decimal  # positive
    currency: str
    merchant: str | None
    card_last4: str | None
    second_amount: Decimal | None = None  # the same payment in a second currency, when the text states it
    second_currency: str | None = None


def _second(found: re.Match[str]) -> tuple[Decimal | None, str | None]:
    groups = found.groupdict()
    raw = groups.get("amt3") or groups.get("amt4")
    currency = groups.get("cur3") or groups.get("cur4")
    if not raw or not currency:
        return None, None
    try:
        value = parse_number(raw)
    except ValueError:
        return None, None
    return (value, currency.upper()) if value > 0 else (None, None)


def _groups(found: re.Match[str]) -> tuple[str, str]:
    amount = found.group("amt1") or found.group("amt2")
    return amount, (found.group("cur1") or found.group("cur2")).upper()


def _last4(text: str) -> tuple[str | None, str]:
    """The card digits and the text with the card clause removed (so it cannot leak into the merchant)."""
    for pattern in CARD_PATTERNS:
        found = pattern.search(text)
        if found:
            cleaned = (text[: found.start()] + " " + text[found.end() :]).strip()
            return found.group("last4"), re.sub(r"[ \t]+", " ", cleaned).strip(" ,;")
    return None, text


def match_text(text: str, patterns: tuple[NotificationPattern, ...] | None = None) -> CardNotification | None:
    """Match one notification text against the pattern table.

    Raises `NotificationIgnored("declined")` for a refused payment that names an amount.
    Returns None when nothing matches (the caller stores the text as unparsed).
    `patterns` overrides the table (tests of a new wording); the default is `PATTERNS`.
    """
    text = collapse(text)
    if not text:
        return None
    if DECLINED_MARKERS.search(text) and _ANY_AMOUNT.search(text):
        raise NotificationIgnored("declined")
    last4, rest = _last4(text)
    compiled = _COMPILED if patterns is None else tuple((p, p.compile()) for p in patterns)
    for pattern, regex in compiled:
        found = regex.search(rest)
        if found is None:
            continue
        raw_amount, currency = _groups(found)
        try:
            amount = parse_number(raw_amount)
        except ValueError:
            continue
        if amount <= 0:
            continue
        merchant = (found.groupdict().get("merchant") or "").strip(" ,;:-") or None
        second_amount, second_currency = _second(found)
        return CardNotification(
            pattern=pattern.name,
            kind=pattern.kind,
            amount=amount,
            currency=currency,
            merchant=merchant[:MERCHANT_MAX] if merchant else None,
            card_last4=last4,
            second_amount=second_amount,
            second_currency=second_currency,
        )
    return None


def content_id(source: str, *parts: str) -> str:
    """Stable id for a notification that has none: a hash of its content (retries repeat it)."""
    digest = hashlib.sha256("\x1f".join((source, *parts)).encode()).hexdigest()
    return f"h:{digest[:40]}"


class VisecaNotification:
    code: ClassVar[str] = "viseca_notification"
    sources: ClassVar[tuple[str, ...]] = (PUSH_SOURCE, MAIL_SOURCE)
    account_kind: ClassVar[AccountKind] = AccountKind.CARD
    institution: ClassVar[str | None] = "Viseca"
    MATCH_POLICY: ClassVar[MatchPolicy] = CARD_POLICY
    parser_version: ClassVar[int] = 2
    mail_senders: ClassVar[tuple[str, ...]] = ()

    def _event(self, source: str, external_id: str, at: dt.datetime, text: str) -> LiveEvent | None:
        found = match_text(text)
        if found is None:
            return None
        signed = found.amount if found.kind == "refund" else -found.amount
        return LiveEvent(
            source=source,
            external_id=external_id,
            event_at=at,
            amount=signed,
            currency=found.currency,
            merchant_raw=found.merchant,
            card_last4=found.card_last4,
            account_label=None,
            balance_after=None,
            second_amount=found.second_amount,
            second_currency=found.second_currency,
        )

    def parse_push(self, payload: PushPayload) -> LiveEvent | None:
        external_id = payload.event_id or content_id(
            PUSH_SOURCE, payload.app, payload.title, payload.text, payload.posted_at.isoformat()
        )
        return self._event(PUSH_SOURCE, external_id, payload.posted_at, f"{payload.title}\n{payload.text}")

    def parse_mail(self, msg: RawMessage) -> LiveEvent | None:
        return self._event(MAIL_SOURCE, msg.message_id, msg.received_at, f"{msg.subject}\n{msg.body_text}")
