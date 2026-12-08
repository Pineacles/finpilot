"""What a booking text says beyond the merchant's name.

Two things the categorization chain and the rule suggestions both need:

1. **Intermediaries.** "PAYPAL *STEAM GAMES", "Google One", "SumUp *Cafe Bar" and "AMZN Mktp" name
   a company the money went THROUGH and, after it, what was bought. The category belongs to the
   second part: PayPal is not a kind of spending. `split` separates the two, so a merchant entry
   for the intermediary itself ("PayPal", "Google") never decides a line that names a sub-merchant.

2. **The card issuer's own category.** Swiss card statements print the merchant's category after
   the place, in brackets: "PAYPAL *STREAMCO, 1234 US (Fernsehen und Radio)". It comes from the
   merchant category code of the card scheme, so it is the best evidence a line carries.
   `card_category` reads it; `CARD_CATEGORIES` says which of the user's categories it means and
   whether it is decisive (a taxi is a taxi) or only a fallback (a "department store" can be
   anything).

Nothing here touches the database.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# An intermediary and the pattern that finds it at the start of a merchant text. The rest of the
# text is the sub-merchant. Order matters: the first match wins.
_INTERMEDIARIES: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (name, re.compile(pattern, re.IGNORECASE))
    for name, pattern in (
        ("PayPal", r"^(?:PAYPAL|PP)\s*\*\s*"),
        ("SumUp", r"^SUMUP\s*\*\s*"),
        ("Square", r"^SQ\s*\*\s*"),
        ("Toast", r"^TST\s*\*\s*"),
        ("Stripe", r"^STRIPE\s*\*\s*"),
        ("Paddle", r"^PADDLE(?:\.NET)?\s*\*\s*"),
        ("FastSpring", r"^FSPRK\s*\*\s*"),
        ("Checkout.com", r"^CKO\s*\*\s*"),
        ("Klarna", r"^KLARNA\s*\*\s*"),
        ("Zettle", r"^(?:IZ|ZETTLE_)\s*\*\s*"),
        ("Google", r"^GOOGLE\s*\*\s*"),
        ("Google", r"^GOOGLE\s+(?=\S)"),
        ("Apple", r"^APPLE\.COM/BILL\b\s*"),
        ("Amazon", r"^(?:AMZN\s+MKTP|AMAZON\s+MKTPLACE|AMZN\s+DIGITAL|AMZN)\b\s*\*?\s*"),
    )
)
_NOISE = re.compile(r"[\s\-*,.]+")


@dataclass(frozen=True, slots=True)
class Split:
    """`intermediary` is None for an ordinary merchant; then `merchant` is the whole text."""

    intermediary: str | None
    merchant: str


def split(text: str | None) -> Split:
    """The intermediary a merchant text starts with (if any) and what was bought through it.

    "PAYPAL *STEAM GAMES" -> (PayPal, "STEAM GAMES"); "Google One" -> (Google, "One");
    "Migros" -> (None, "Migros"); "PAYPAL *" -> (PayPal, "") (nothing is known about the purchase).
    """
    cleaned = (text or "").strip().lstrip("- ").strip()
    for name, pattern in _INTERMEDIARIES:
        found = pattern.match(cleaned)
        if found:
            rest = _NOISE.sub(" ", cleaned[found.end() :]).strip()
            # "PAYPAL *GOOGLE YOUTUBE": the purchase is what the second intermediary sold.
            inner = split(rest) if rest else None
            if inner is not None and inner.intermediary and inner.merchant:
                return Split(name, f"{inner.intermediary} {inner.merchant}")
            return Split(name, rest)
    return Split(None, cleaned)


def is_intermediary_name(name: str | None) -> bool:
    """A merchant entry that stands for an intermediary itself ("PayPal", "Google", "Amazon")."""
    folded = (name or "").strip().casefold()
    return folded in {n.casefold() for n, _ in _INTERMEDIARIES}


_BRACKET = re.compile(r"\(([^()]{3,60})\)\s*$")

# The issuer's category (as printed, German) -> the user's category names to try in order, and
# whether it decides the line even against a merchant entry. Names the user does not have are
# skipped; when none exists the line is left to the rest of the chain.
_DECISIVE = True
_FALLBACK = False
CARD_CATEGORIES: dict[str, tuple[tuple[str, ...], bool]] = {
    "supermärkte, lebensmittel": (("Supermarket", "Groceries"), _DECISIVE),
    "discounter": (("Supermarket", "Groceries"), _DECISIVE),
    "lebensmittel, spezialgeschäfte": (("Supermarket", "Groceries"), _FALLBACK),
    "bäckereien": (("Cafe & Snacks", "Supermarket", "Groceries"), _FALLBACK),
    "tankstellen": (("Fuel",), _DECISIVE),
    "restaurants": (("Restaurants", "Dining"), _DECISIVE),
    "fastfood-restaurants": (("Restaurants", "Dining"), _FALLBACK),
    "bars, nachtclubs": (("Going Out", "Restaurants", "Dining"), _DECISIVE),
    "taxis": (("Taxi & Rides", "Transport", "Public Transport"), _DECISIVE),
    "parkhäuser, parkplätze": (("Parking",), _DECISIVE),
    "öffentlicher verkehr": (("Public Transport", "Transport"), _DECISIVE),
    "eisenbahnen": (("Public Transport", "Transport"), _DECISIVE),
    "fluggesellschaften": (("Flights", "Travel"), _DECISIVE),
    "hotels, beherbergungsbetriebe": (("Accommodation", "Travel"), _DECISIVE),
    "reiseagenturen, -veranstalter": (("Travel",), _FALLBACK),
    "autovermietung": (("Travel",), _FALLBACK),
    "autogaragen": (("Maintenance", "Car"), _FALLBACK),
    "kinos": (("Going Out", "Entertainment"), _DECISIVE),
    "freizeitaktivitäten": (("Going Out", "Entertainment"), _FALLBACK),
    "freizeit-, vergnügungsparks": (("Going Out", "Entertainment"), _DECISIVE),
    "spielhallen": (("Going Out", "Gaming", "Entertainment"), _FALLBACK),
    "glücksspiele, lotto, wetten": (("Lottery & Gambling",), _DECISIVE),
    "digitalprodukte, games": (("Gaming",), _FALLBACK),
    "digitalprodukte, filme, musik": (("Subscriptions", "Entertainment"), _FALLBACK),
    "fernsehen und radio": (("Subscriptions", "Entertainment"), _FALLBACK),
    "telekommunikationsdienste": (("Mobile", "Telecom", "Internet"), _FALLBACK),
    "internet, webhosting, netzwerk": (("Subscriptions", "Internet"), _FALLBACK),
    "bekleidung und accessoires": (("Clothing", "Shopping"), _FALLBACK),
    "schuhgeschäfte": (("Clothing", "Shopping"), _FALLBACK),
    "elektronikhandel": (("Electronics", "Shopping"), _FALLBACK),
    "buchhandlungen": (("Learning", "Shopping"), _FALLBACK),
    "spielwaren, spielzeuge": (("Shopping",), _FALLBACK),
    "bau- und hobbymärkte": (("Household", "Shopping"), _FALLBACK),
    "rasen- und gartenzubehör": (("Household", "Shopping"), _FALLBACK),
    "möbel, einrichtung": (("Household", "Shopping"), _FALLBACK),
    "apotheken": (("Medical", "Health"), _DECISIVE),
    "ärzte": (("Medical", "Health"), _DECISIVE),
    "zahnärzte": (("Medical", "Health"), _DECISIVE),
    "coiffeur, kosmetik": (("Personal Care",), _DECISIVE),
    "fitnesscenter": (("Fitness",), _DECISIVE),
    "versicherungen": (("Insurance",), _FALLBACK),
    "geldüberweisung": (("Transfer",), _DECISIVE),
    "finanzdienstleistungen": (("Transfer", "Finance"), _FALLBACK),
    "bargeldbezug am bancomat": (("Cash",), _DECISIVE),
}
# Deliberately absent (they say nothing about the kind of spending, so the line stays for a rule or
# for review): Gemischtwarenhandlung, Warenhäuser, Computersoftware, Business Services,
# Professional Services, Diverse Dienstleistungen, Fachgeschäfte Diverses, Online Services.


def card_category(description: str | None) -> str | None:
    """The issuer's category printed in brackets at the end of a card line, lower-cased, or None
    when the line has none or the brackets hold something else (a person's name, a reference)."""
    found = _BRACKET.search(description or "")
    if not found:
        return None
    label = " ".join(found.group(1).split()).casefold()
    return label if label in CARD_CATEGORIES else None


def card_category_choice(description: str | None, category_ids: dict[str, str]) -> tuple[str, bool] | None:
    """`(category_id, decisive)` for the issuer's category of a line, picking the first of its
    names the user has (`category_ids`: name -> id); None when there is nothing to go on."""
    label = card_category(description)
    if label is None:
        return None
    names, decisive = CARD_CATEGORIES[label]
    for name in names:
        cid = category_ids.get(name)
        if cid:
            return cid, decisive
    return None


# Receivers that are a way of moving money, not a purchase: a card issuer collecting its bill, a
# remittance service. Matched as whole phrases in the lower-cased text. An instalment plan for a
# thing that was bought (a consumer-credit firm) is NOT here: its instalments are the spending.
MONEY_MOVEMENT = (
    "viseca payment services",
    "viseca card services",
    "cembra money bank",
    "cembra",
    "swisscard",
    "cornercard",
    "migros bank cumulus",
    "money send",
    "wise payments",
    "wise europe",
)


def is_money_movement(text: str | None) -> bool:
    folded = " ".join((text or "").casefold().split())
    if any(phrase in folded for phrase in MONEY_MOVEMENT):
        return True
    # "Wise" alone is a word in other names ("Wisekey", "Likewise AG"): only as the whole receiver.
    return bool(re.fullmatch(r"(?:zahlung\s+)?wise(?:,.*)?", folded))
