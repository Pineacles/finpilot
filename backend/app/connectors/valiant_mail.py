"""Valiant bank notification text (live connector, e-mail body).

Wording, German first (taken from the notification mails the bank sends):

    Belastung von CHF 30.02 auf dem Konto main. Neuer Saldo CHF 6'170.84.
    Gutschrift von CHF 3'500.00 auf dem Konto main. Neuer Saldo CHF 9'670.84.

`Belastung` is a debit (negative amount), `Gutschrift` a credit. The account label ("main") is
what the user typed as the label of the account. The new balance is optional. A line such as
`Buchungstext: ...` (or `Verwendungszweck`, `Mitteilung`, `Zahlungsempfaenger`) after the sentence
becomes the counterparty text when present. Whitespace, apostrophe or space grouping and a decimal
comma are tolerated. Anything else returns None (the caller stores it as unparsed).

Pure: no database, no clock, no network, never logs amounts.
"""

from __future__ import annotations

import re
from typing import ClassVar

from app.connectors._notification import NUMBER, collapse, parse_number
from app.connectors.base import (
    BANK_POLICY,
    AccountKind,
    LiveEvent,
    MatchPolicy,
    NotSupported,
    PushPayload,
    RawMessage,
)

SOURCE = "valiant_mail"
LABEL_MAX = 64
MERCHANT_MAX = 255

_CUR = r"[A-Za-z]{3}"
_SENTENCE = re.compile(
    rf"(?P<kind>Belastung|Gutschrift)\s+von\s+(?:(?P<cur>{_CUR})\s*)?(?P<amount>{NUMBER})(?:\s*(?P<cur_after>{_CUR}))?"
    r"\s+auf\s+dem\s+Konto\s+(?P<label>[^\n]+?)\s*\.(?=\s|$)"
    rf"(?:\s+Neuer\s+Saldo\s+(?:(?P<bal_cur>{_CUR})\s*)?(?P<balance>-?{NUMBER}))?",
    re.IGNORECASE,
)
_COUNTERPARTY = re.compile(
    r"^\s*(?:Buchungstext|Verwendungszweck|Mitteilung|Zahlungsempf(?:ae|ä)nger|Beg(?:ue|ü)nstigter|Auftraggeber)"
    r"\s*:\s*(?P<text>.+?)\s*$",
    re.IGNORECASE | re.MULTILINE,
)


def _counterparty(text: str) -> str | None:
    found = _COUNTERPARTY.search(text)
    return found.group("text")[:MERCHANT_MAX] if found else None


class ValiantMail:
    code: ClassVar[str] = "valiant_mail"
    sources: ClassVar[tuple[str, ...]] = (SOURCE,)
    account_kind: ClassVar[AccountKind] = AccountKind.BANK
    institution: ClassVar[str | None] = "Valiant"
    MATCH_POLICY: ClassVar[MatchPolicy] = BANK_POLICY
    parser_version: ClassVar[int] = 1
    mail_senders: ClassVar[tuple[str, ...]] = ()  # the user sets the sender address in settings

    def parse_mail(self, msg: RawMessage) -> LiveEvent | None:
        text = collapse(f"{msg.subject}\n{msg.body_text}")
        found = _SENTENCE.search(text)
        if found is None:
            return None
        try:
            amount = parse_number(found.group("amount"))
            balance = parse_number(found.group("balance")) if found.group("balance") else None
        except ValueError:
            return None
        if amount == 0:
            return None
        if found.group("kind").lower() == "belastung":
            amount = -amount
        written = found.group("cur") or found.group("cur_after")
        currency = written.upper() if written else None  # none written: the account's own currency
        label = found.group("label").strip()[:LABEL_MAX]
        return LiveEvent(
            source=SOURCE,
            external_id=msg.message_id,
            event_at=msg.received_at,
            amount=amount,
            currency=currency,
            merchant_raw=_counterparty(text[found.end() :]),
            card_last4=None,
            account_label=label or None,
            balance_after=balance,
        )

    def parse_push(self, payload: PushPayload) -> LiveEvent | None:
        raise NotSupported("The bank notification connector reads mails only")
