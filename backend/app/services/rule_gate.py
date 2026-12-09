"""The strict gate of categorization rules: which patterns a rule may use.

A rule files lines under a category on import. It must name ONE merchant or receiver, never a way
of paying: "TWINT", "Apple Pay", "Kartenzahlung", "Debit", "SEPA", "Zahlung" and the like appear on
thousands of unrelated lines, so a rule on them would file a pizza and a rent payment together.

This module is the one place for that knowledge: the word list (`CHANNEL_WORDS`,
`CHANNEL_PHRASES`), the static checks of a pattern (`pattern_problems`, no database) and the
counterparty key that tells two receivers apart (`counterparty_key`). The check that a rule does not
catch too many different receivers needs the user's lines and lives in `rule_preview`.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

from app.models.enums import MatchField, MatchType
from app.services import descriptor

# Payment channels, card schemes and generic bank wording. Compared as whole lower-case words with
# accents folded (ue for ü). Add a word here and every rule path (agent, dashboard, suggestions) refuses it.
CHANNEL_WORDS = frozenset(
    {
        "twint", "paypal", "debit", "debitkarte", "maestro", "mastercard", "visa", "vpay", "postcard",
        "sepa", "ebanking", "ebill", "lsv", "dd", "kartenzahlung", "kartenkauf", "kartenumsatz",
        "kreditkarte", "karte", "card", "zahlung", "zahlungen", "bezahlung", "einkauf", "einkaeufe",
        "kauf", "belastung", "gutschrift", "lastschrift", "dauerauftrag", "auftrag", "ueberweisung",
        "vergutung", "verguetung", "transaktion", "payment", "payments", "purchase", "pos", "nfc",
        "kontaktlos", "contactless",
        "referenz", "ref", "nr", "von", "an", "fuer", "mit", "und", "the", "and", "for", "to", "via",
        "ch", "chf", "eur", "usd", "ag", "gmbh", "sa", "sarl",
    }
)  # fmt: skip
# Several words that are one channel ("Apple Pay"): removed before the single words are looked at.
CHANNEL_PHRASES = (
    "apple pay",
    "google pay",
    "samsung pay",
    "garmin pay",
    "fitbit pay",
    "e banking",
    "e bill",
    "debit mastercard",
    "visa debit",
    "visa debit card",
    "twint belastung",
    "twint gutschrift",
    "e payment",
)
DISTINCT_MIN = 3  # letters a word needs to name a merchant
IBAN_MIN = 15
MAX_PATTERN_WORDS_FOR_REGEX = 30

_FOLD = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss", "é": "e", "è": "e", "ê": "e", "à": "a"})
_WORD = re.compile(r"[a-z]+")
_PHRASES = sorted((p.split() for p in CHANNEL_PHRASES), key=len, reverse=True)


def words(text: str) -> list[str]:
    """The lower-case letter words of `text`, accents folded, digits and punctuation dropped."""
    folded = unicodedata.normalize("NFKD", text.casefold().translate(_FOLD))
    folded = "".join(ch for ch in folded if not unicodedata.combining(ch))
    return _WORD.findall(folded)


def _without_channels(tokens: list[str]) -> list[str]:
    out: list[str] = []
    i = 0
    while i < len(tokens):
        for phrase in _PHRASES:
            if tokens[i : i + len(phrase)] == phrase:
                i += len(phrase)
                break
        else:
            if tokens[i] not in CHANNEL_WORDS:
                out.append(tokens[i])
            i += 1
    return out


def distinctive_words(text: str) -> list[str]:
    """The words of `text` that are neither payment wording nor too short to name a merchant."""
    return [w for w in _without_channels(words(text)) if len(w) >= DISTINCT_MIN]


def counterparty_key(*candidates: str | None) -> str:
    """One key per receiver: the first non-empty candidate, without channel wording, digits and
    punctuation ("TWINT Swisslos 12.03." and "Swisslos" are one receiver). Empty when nothing is left."""
    for text in candidates:
        if text and text.strip():
            return " ".join(_without_channels(words(text)))
    return ""


CUT_MIN = 8
CUT_LAST_MIN = 1


def same_cut(a: str, b: str) -> bool:
    """Two receiver keys that are one merchant text cut off at different lengths by a card
    statement ("eleven hanyangdaians" / "eleven hanyangdaiansan", "patreon inc m" / "patreon inc me"):
    the same words, and the last word of one is the start of the other's. The shorter must be long
    enough to name a merchant, so "migros" and "migrol" or two short names never merge."""
    short, long = sorted((a.split(), b.split()), key=lambda w: sum(map(len, w)))
    if not short or len(short) != len(long) or short[:-1] != long[:-1]:
        return False
    return (
        len(short[-1]) >= CUT_LAST_MIN and long[-1].startswith(short[-1]) and sum(map(len, short)) >= CUT_MIN
    )


def merge_cuts(keys: list[str]) -> dict[str, str]:
    """Each key -> the key it counts under, with cut-off spellings of one merchant text folded
    into the longest one. The answer does not depend on the order of `keys`. A short key that two
    different longer texts both start with ("photo va" before "photo vault" and "photo valley") is
    ambiguous and stays on its own, as does a key without a name ("?...")."""
    out = {k: k for k in keys}
    named = sorted({k for k in keys if k and not k.startswith("?")}, key=lambda k: (-len(k), k))
    for key in named:
        longer = [k for k in named if k != key and len(k) >= len(key) and same_cut(key, k)]
        if not longer:
            continue
        top = longer[0]
        if all(k == top or same_cut(k, top) for k in longer):
            out[key] = out.get(top, top)
    return out


@dataclass(frozen=True, slots=True)
class Problem:
    code: str  # channel_only | pipe_list | too_short | not_an_iban | regex_too_broad
    message: str


def pattern_problems(match_field: str, match_type: str, pattern: str) -> list[Problem]:
    """Why `pattern` is too broad for a rule, from its text alone (empty list: it passes)."""
    cleaned = pattern.strip()
    if not cleaned:
        return []  # the pattern validator reports an empty pattern
    if "|" in cleaned:
        return [
            Problem(
                "pipe_list",
                "A rule names one merchant: split a list like 'a|b' into one rule per merchant",
            )
        ]
    if match_field == MatchField.COUNTERPARTY_IBAN.value:
        compact = re.sub(r"\s+", "", cleaned)
        if len(compact) < IBAN_MIN or not compact.isalnum():
            return [Problem("not_an_iban", "An IBAN rule needs the full IBAN of the receiver")]
        return []
    if match_field == MatchField.MERCHANT_RAW.value and match_type == MatchType.EQUALS.value:
        # The whole merchant text of one seller behind an intermediary ("PAYPAL *X.", "SQ *KM"):
        # short, but an exact match of it is that seller's lines and nobody else's. The
        # intermediary alone ("PAYPAL", "PAYPAL *") stays refused below.
        parts = descriptor.split(cleaned)
        if parts.intermediary and parts.merchant and _without_channels(words(cleaned)):
            return []
    probe = cleaned
    if match_type == MatchType.REGEX.value:
        probe = re.sub(r"\\[a-zA-Z]|[\^$.*+?()\[\]{}\\]", " ", cleaned)
        if re.search(r"\.[*+]|\\w[*+]|\\S[*+]", cleaned) and len(distinctive_words(probe)) == 0:
            return [Problem("regex_too_broad", "This regular expression matches almost anything")]
    tokens = words(probe)
    if not tokens:
        return [
            Problem(
                "too_short", "The pattern needs the merchant's name (letters), not only digits or symbols"
            )
        ]
    if not distinctive_words(probe):
        channel = [w for w in tokens if w in CHANNEL_WORDS]
        if channel or any(" ".join(tokens).find(p) >= 0 for p in CHANNEL_PHRASES):
            return [
                Problem(
                    "channel_only",
                    f"'{cleaned[:60]}' is a payment channel or generic bank wording, not a merchant: it would match lines of "
                    "many unrelated receivers. Use the receiver's own name or IBAN",
                )
            ]
        return [Problem("too_short", f"'{cleaned[:60]}' is too short to name one merchant")]
    return []
