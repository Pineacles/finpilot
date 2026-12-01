"""Normalisation of statement lines and the fallback identity key (plan B.2).

Pure module: no database, no I/O, no clock. Everything here is deterministic, so the same
statement imported twice, or two overlapping statements, produce the same keys.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date as Day
from decimal import Decimal
from uuid import UUID

from app.connectors.base import StatementLine
from app.core.money import to_money

# --------------------------------------------------------------------------- text

_PUNCT = re.compile(r"[^\w\s]|_", re.UNICODE)
_SPACES = re.compile(r"\s+")
# Card-terminal noise that carries no merchant identity. Applied to the casefolded text.
_LEADING_NOISE = re.compile(
    r"^(?:(?:sumup|sq|square|paypal|pp|twint|zettle|izettle|stripe)\s*\*+\s*"
    r"|(?:kartenzahlung|kartenkauf|debitkarte|debit card|card payment|eftpos|pos|kauf)\b[\s:/-]*)+"
)
_DATE_TOKEN = re.compile(r"\b\d{1,2}[./-]\d{1,2}(?:[./-]\d{2,4})?\b")
_TIME_TOKEN = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?\b")
_CARD_MASK = re.compile(r"\b(?:x{2,}|\*{2,})\d{2,4}\b")
_LONG_DIGITS = re.compile(r"\b\d{4,}\b")


def _fold(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


def normalize_merchant(text: str | None) -> str:
    """Canonical merchant string for similarity: case, punctuation and terminal noise removed.

    Removes payment-processor prefixes ("SumUp *"), dates, times, masked card numbers and
    long digit runs (terminal and store ids). Short numbers stay ("7 eleven"). Returns ""
    when nothing identifying is left, which callers treat as "no merchant".
    """
    if not text:
        return ""
    value = _fold(text)
    value = _LEADING_NOISE.sub("", value)
    value = _CARD_MASK.sub(" ", value)
    value = _DATE_TOKEN.sub(" ", value)
    value = _TIME_TOKEN.sub(" ", value)
    value = _LONG_DIGITS.sub(" ", value)
    value = _PUNCT.sub(" ", value)
    return _SPACES.sub(" ", value).strip()


def normalize_description(text: str | None) -> str:
    """Canonical description for the identity key: NFKC, casefold, collapsed whitespace.

    Punctuation and digits are kept on purpose: they can be the only thing that tells two
    different payments apart (an invoice number).
    """
    if not text:
        return ""
    return _SPACES.sub(" ", _fold(text)).strip()


# --------------------------------------------------------------------------- dedup key


def _amount_text(amount: Decimal) -> str:
    """Scale-independent text for an amount: 5, 5.0 and 5.00 hash the same; zero has no sign."""
    if amount == 0:
        return "0"
    return format(amount.normalize(), "f")


def _date_text(value: Day | None) -> str:
    return value.isoformat() if value is not None else ""


def dedup_key(
    account_id: UUID | str,
    booking_date: Day | None,
    value_date: Day | None,
    amount: Decimal,
    description: str | None,
    occurrence: int,
) -> str:
    """sha256 hex of (account_id, booking_date, value_date, amount, description, occurrence).

    Fields and why:
    - account_id: the same payment on two accounts is two rows (and the unique index is per account).
    - booking_date, value_date: the bank's own dates; stable across re-exports of a statement.
      The event `date` is deliberately NOT included: for cards it is the purchase date, which
      some exports omit or shift, while the booking dates are what the bank repeats verbatim.
    - amount: normalised text, so 5, 5.0 and 5.00 hash the same.
    - description: `normalize_description`, so case and spacing noise does not change the key.
    - occurrence: 0-based count of earlier lines in the same statement with the same other
      fields. Two genuine identical payments on one day get 0 and 1 and stay apart.
    Not included: currency (fixed per account), merchant, counterparty and card fields (derived
    from the same raw text, and parsers may improve them between imports), and `external_ref`
    (lines that have one never use this key).

    The tuple is JSON-encoded before hashing so no field value can masquerade as a separator.
    """
    if occurrence < 0:
        raise ValueError("occurrence must be >= 0")
    payload = json.dumps(
        [
            str(account_id),
            _date_text(booking_date),
            _date_text(value_date),
            _amount_text(amount),
            normalize_description(description),
            occurrence,
        ],
        ensure_ascii=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("ascii")).hexdigest()


# --------------------------------------------------------------------------- lines


@dataclass(frozen=True, slots=True)
class NormalizedLine:
    """A booked statement row ready for dedup and matching; mirrors the `transactions` columns.

    `index` is the 0-based position inside the statement and is part of the line's identity
    for tie-breaking, so it must be unique per statement. `dedup_key` is set only when the
    source gave no `external_ref` (plan B.2).
    """

    index: int
    external_ref: str | None
    dedup_key: str | None
    date: Day
    booking_date: Day | None
    value_date: Day | None
    amount: Decimal
    currency: str
    original_amount: Decimal | None
    original_currency: str | None
    description: str
    merchant_raw: str | None
    counterparty_name: str | None
    counterparty_iban: str | None
    card_last4: str | None
    bank_tx_code: str | None
    hint_kind: str | None
    state: str | None
    # Not part of the identity or the facts a merge replaces: the issuer's exchange rate and the
    # payment's structured creditor reference, written once when the row is created or merged.
    fx_rate: Decimal | None = None
    creditor_ref: str | None = None
    # 0-based count of earlier lines of the same statement with the same identity tuple. The
    # database layer (`ingest.dedup`) may shift it to align with keys already in the ledger.
    occurrence: int = 0

    def identity_tuple(self) -> tuple[Day | None, Day | None, str, str]:
        """The fields a reference-less line's key is built from, without the occurrence."""
        return (
            self.booking_date,
            self.value_date,
            _amount_text(self.amount),
            normalize_description(self.description),
        )


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def _clean_ref(value: str | None) -> str | None:
    """`NOTPROVIDED` and blanks count as an absent reference (plan B.2)."""
    ref = _clean(value)
    if ref is None or ref.upper() == "NOTPROVIDED":
        return None
    return ref


def normalize_lines(account_id: UUID | str, lines: Sequence[StatementLine]) -> tuple[NormalizedLine, ...]:
    """Normalise the lines of ONE statement, in statement order, and assign dedup keys.

    Amounts are rounded to the currency's minor unit, currencies upper-cased, blank strings
    become None. Lines without an `external_ref` get a `dedup_key` whose occurrence counter
    counts earlier lines of this statement with the same key fields.
    """
    seen: dict[tuple[Day | None, Day | None, str, str], int] = {}
    seen_refs: set[str] = set()
    out: list[NormalizedLine] = []
    for index, raw in enumerate(lines):
        currency = raw.currency.strip().upper()
        amount = to_money(raw.amount, currency)
        original_currency = _clean(raw.original_currency)
        original_currency = original_currency.upper() if original_currency else None
        original_amount = (
            to_money(raw.original_amount, original_currency or currency)
            if raw.original_amount is not None
            else None
        )
        external_ref = _clean_ref(raw.external_ref)
        if external_ref is not None:
            if external_ref in seen_refs:
                # A source that repeats a reference inside one statement is ambiguous: the first
                # line keeps it, later ones fall back to the occurrence key so none is dropped.
                external_ref = None
            else:
                seen_refs.add(external_ref)
        key: str | None = None
        occurrence = 0
        if external_ref is None:
            tuple_key = (
                raw.booking_date,
                raw.value_date,
                _amount_text(amount),
                normalize_description(raw.description),
            )
            occurrence = seen.get(tuple_key, 0)
            seen[tuple_key] = occurrence + 1
            key = dedup_key(account_id, raw.booking_date, raw.value_date, amount, raw.description, occurrence)
        out.append(
            NormalizedLine(
                index=index,
                external_ref=external_ref,
                dedup_key=key,
                date=raw.date,
                booking_date=raw.booking_date,
                value_date=raw.value_date,
                amount=amount,
                currency=currency,
                original_amount=original_amount,
                original_currency=original_currency,
                description=raw.description.strip(),
                merchant_raw=_clean(raw.merchant_raw),
                counterparty_name=_clean(raw.counterparty_name),
                counterparty_iban=_clean(raw.counterparty_iban),
                card_last4=_clean(raw.card_last4),
                bank_tx_code=_clean(raw.bank_tx_code),
                hint_kind=str(raw.hint_kind) if raw.hint_kind is not None else None,
                state=_clean(raw.state),
                fx_rate=raw.fx_rate,
                creditor_ref=_clean(raw.creditor_ref),
                occurrence=occurrence,
            )
        )
    return tuple(out)
