"""The categorization rule chain (everything except the optional AI step).

Layers, in priority order:

0. Explicit rules (`categorization_rules` without a merchant): first match by priority wins and
   can set a category and/or a transaction kind.
1. Money movement: a card issuer collecting its bill or a remittance is a transfer, not spending.
2. The card issuer's own category when it is decisive ("Taxis", "Tankstellen"; `descriptor`).
3. Merchant database: exact pattern, then fuzzy match against merchant names and patterns. A line
   bought THROUGH an intermediary ("PAYPAL *STEAM GAMES") is matched on what was bought: the entry
   for the intermediary itself never decides it.
4. The card issuer's category when it is only a hint ("Digitalprodukte, Games").
5. Keywords: person-to-person TWINT, incoming money, "Verguetung", Swiss transaction types.
6. History: the same merchant name was categorized before BY A PERSON OR A RULE. An automatic
   category is never evidence for the next one (a wrong guess would repeat itself).
7. The user's own classifier model (trained by a job on the same trusted lines, never inline).
8. Nothing: the row stays uncategorized for the optional AI step or manual review.

`Categorizer` loads the user's merchants, patterns, rules and category names once, so a file with
thousands of lines does not repeat those queries per line.
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from thefuzz import fuzz

from app.models.categorization import CategorizationRule, Category, Merchant
from app.models.enums import CategorySource
from app.models.ledger import Transaction
from app.services import classifier, descriptor, rules
from app.services.merchant_patterns import load_patterns

logger = logging.getLogger(__name__)

# Swiss transaction normalization
PREFIXES = [
    (r"^TWINT\s+(Belastung|Gutschrift)\s*[-:]?\s*", "twint"),
    (r"^Zahlung\s*-\s*PAYPAL\s*\*", "paypal"),
    (r"^Zahlung\s*-\s*", "card"),
    (r"^E-Banking\s+Auftrag\s*", "e-banking"),
    (r"^Lastschrift\s*", "direct_debit"),
    (r"^Dauerauftrag\s*", "standing_order"),
    (r"^Belastung\s+eBill\s*", "ebill"),
    (r"^Einzahlung\s*-\s*", "deposit"),
    (r"^Tankomat\s*-\s*", "fuel"),
    (r"^Kartenzahlung\s*", "card"),
]

# Known Swiss transaction types that map directly to categories
DIRECT_CATEGORY_MAP = {
    "gehaltszahlung": "Salary",
    "lohnzahlung": "Salary",
    "miete": "Rent",
    "mietzins": "Rent",
    "bargeldbezug": "Cash",
    "bancomat": "Cash",
    "einzahlung": "Cash",
    "setgebühr": "Bank Fees",
    "setgebuhr": "Bank Fees",
    "kontoführung": "Bank Fees",
    "kontofuhrung": "Bank Fees",
    "viseca payment services": "Transfer",
    "viseca card services": "Transfer",
    "cembra": "Transfer",
    "cumulus": "Transfer",
    "migros bank cumulus": "Transfer",
    "steuern": "Taxes",
    "steueramt": "Taxes",
    "serafe": "Utilities",
    "billag": "Utilities",
}

FUZZY_THRESHOLD = 80  # Minimum fuzz ratio for a merchant match
CLASSIFIER_MIN_CONFIDENCE = 0.8  # a guess must be nearly sure: an open line is better than a wrong one

# Legacy method names (kept for callers and tests) and the `category_source` each one stores.
SOURCE_BY_METHOD = {
    "rule": CategorySource.RULE.value,
    "merchant_db": CategorySource.MERCHANT.value,
    "keyword": CategorySource.RULE.value,
    "history": CategorySource.HISTORY.value,
    "classifier": CategorySource.CLASSIFIER.value,
    "card": CategorySource.CARD.value,
}
# Whose categories count as evidence for history and for training: a person's choice, a rule the
# person approved, or the card issuer's own category. Never a guess of this chain.
TRUSTED_SOURCES = (
    CategorySource.USER.value,
    CategorySource.AGENT.value,
    CategorySource.RULE.value,
    CategorySource.CARD.value,
)  # not "trip": Travel on a trip says where the money was spent, not what the merchant sells


def normalize_description(raw: str) -> dict[str, str | None]:
    """Clean a Swiss bank transaction description into a merchant name."""
    text = raw.strip()
    payment_method = None

    for pattern, method in PREFIXES:
        if re.match(pattern, text, re.IGNORECASE):
            text = re.sub(pattern, "", text, flags=re.IGNORECASE)
            payment_method = method
            break

    # Strip reference numbers, dates, card numbers, phone numbers
    text = re.sub(r"\d{2}\.\d{2}\.\d{2,4}\s*\d{2}:\d{2}", "", text)  # datetime
    text = re.sub(r"\d{2}\.\d{2}\.\d{2,4}", "", text)  # date
    text = re.sub(r"Karten?-?Nr\.?\s*\d+\*+\d+", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\+\d{10,}", "", text)  # phone numbers
    text = re.sub(r"\b\d{10,}\b", "", text)  # long reference numbers
    text = re.sub(r"\s*-\s*$", "", text)  # trailing dash
    text = re.sub(r"\s+", " ", text).strip()

    return {"merchant": text, "payment_method": payment_method, "normalized": text.lower()}


def is_person_name(text: str) -> bool:
    """Check if the cleaned merchant looks like a person name (not a business)."""
    cleaned = re.sub(r"\+\d+", "", text).strip()
    cleaned = re.sub(r"\d{10,}", "", cleaned).strip()
    if not cleaned:
        return False
    words = cleaned.split()
    if len(words) > 3:
        return False
    if any(c in cleaned for c in [".", "&", "GmbH", "AG", "SA", "Sàrl", "@"]):
        return False
    return all(w[0].isupper() and w[1:].islower() if len(w) > 1 else True for w in words)


_WORD = re.compile(r"[^\W\d_]+")
FUZZY_MIN_WORD = 5  # shorter words ("salt", "bp") only ever match exactly, never fuzzily
FUZZY_MAX_LEN_DIFF = 2  # a different length beyond a typo or two is a different word


def _words(text: str) -> list[str]:
    return _WORD.findall(text.lower())


def _fuzzy_word_score(candidate: list[str], words: list[str]) -> int:
    """Best similarity of `candidate` (the words of a merchant name or pattern) to any run of the
    same number of whole words in `words`, or 0. Whole words only: "swisscom" is never found inside
    "swisscharge", and the first letter, the length (within a typo or two) and the ratio must agree,
    so a different brand that shares a prefix or suffix does not match."""
    joined = "".join(candidate)
    if len(joined) < FUZZY_MIN_WORD:
        return 0
    n = len(candidate)
    best = 0
    for i in range(len(words) - n + 1):
        run = "".join(words[i : i + n])
        if run[:1] != joined[:1] or abs(len(run) - len(joined)) > FUZZY_MAX_LEN_DIFF:
            continue
        best = max(best, fuzz.ratio(joined, run))
    return best


def exact_pattern_match(
    merchants: list[Merchant], patterns_by_merchant: dict[str, list[str]], search_text: str
) -> Merchant | None:
    """The merchant one of whose patterns appears in the text (no fuzziness)."""
    search_lower = search_text.lower()
    for m in merchants:
        for p in patterns_by_merchant.get(m.id, []):
            if p and p.lower() in search_lower:
                return m
    return None


def _fuzzy_match_merchant(
    merchants: list[Merchant], patterns_by_merchant: dict[str, list[str]], search_text: str
) -> Merchant | None:
    """Match against the merchant DB: an exact pattern substring first, then a typo-tolerant match
    on whole words (see `_fuzzy_word_score`)."""
    search_lower = search_text.lower()

    exact = exact_pattern_match(merchants, patterns_by_merchant, search_text)
    if exact is not None:
        return exact

    words = _words(search_lower)
    best_match: Merchant | None = None
    best_score = 0
    for m in merchants:
        for text in (m.name, *patterns_by_merchant.get(m.id, [])):
            candidate = _words(text) if text else []
            if not candidate:
                continue
            score = _fuzzy_word_score(candidate, words)
            if score > best_score:
                best_score = score
                best_match = m

    if best_score >= FUZZY_THRESHOLD and best_match:
        return best_match
    return None


@dataclass(frozen=True, slots=True)
class Categorization:
    """The outcome of the chain for one line."""

    category_id: str | None
    merchant: str
    method: str  # merchant_db | keyword | rule | history | classifier | unmatched
    confidence: float
    kind: str | None = None  # set by a rule, else None (the caller keeps the line's own kind)
    merchant_id: str | None = None

    @property
    def source(self) -> str | None:
        return SOURCE_BY_METHOD.get(self.method)


class Categorizer:
    """The rule chain for one user, with the user's reference data loaded once."""

    def __init__(
        self,
        user_id: str,
        merchants: list[Merchant],
        patterns: dict[str, list[str]],
        explicit_rules: list[CategorizationRule],
        categories: dict[str, str],
    ) -> None:
        self.user_id = user_id
        self._merchants = merchants
        self._patterns = patterns
        self._rules = explicit_rules
        self._categories = categories  # name -> id
        self._types: dict[str, str] = {}  # id -> income | expense | transfer (empty: not checked)
        self.hits: list[CategorizationRule] = []

    @classmethod
    async def load(cls, db: AsyncSession, user_id: str) -> Categorizer:
        merchants = list(
            (await db.execute(select(Merchant).where(Merchant.user_id == user_id))).scalars().all()
        )
        patterns = await load_patterns(db, user_id, [m.id for m in merchants])
        explicit = await rules.list_rules(db, user_id, standalone_only=True)
        rows = (
            await db.execute(
                select(Category.id, Category.name, Category.type).where(Category.user_id == user_id)
            )
        ).all()
        categories = {name: cid for cid, name, _ in rows}
        made = cls(user_id, merchants, patterns, explicit, categories)
        made._types = {cid: kind for cid, _, kind in rows}
        return made

    def _category(self, name: str) -> str | None:
        return self._categories.get(name)

    def _fits_direction(self, category_id: str, amount: Decimal) -> bool:
        """A guess never files money going out under an income category, or money coming in under
        an expense: the direction of a line is a fact, the guess is not."""
        kind = self._types.get(category_id)
        if kind == "income":
            return amount > 0
        if kind == "expense":
            return amount < 0
        return True

    async def categorize(
        self,
        db: AsyncSession,
        *,
        description: str,
        amount: Decimal,
        counterparty: str = "",
        payment_method: str = "",
        merchant_raw: str | None = None,
        counterparty_iban: str | None = None,
        account_id: str | None = None,
    ) -> Categorization:
        parsed = normalize_description(description)
        merchant_name = counterparty or str(parsed["merchant"])
        normalized = str(parsed["normalized"])
        pm = payment_method or parsed["payment_method"] or ""

        # 0. Explicit rules: the user's own instructions come first.
        timed_out: list[CategorizationRule] = []
        hit = None
        if self._rules:
            data = rules.RuleInput(
                description=description,
                merchant_raw=merchant_raw,
                counterparty_name=counterparty or None,
                counterparty_iban=counterparty_iban,
                amount=amount,
                account_id=account_id,
            )
            hit = await asyncio.to_thread(rules.first_match, self._rules, data, timed_out)
        for slow in timed_out:  # skipped for this line; off, and out of this run, after repeated timeouts
            if rules.register_timeout(slow):
                self._rules = [r for r in self._rules if r is not slow]
                logger.warning("categorization rule disabled after repeated timeouts")
        if hit is not None and (hit.category_id is not None or hit.set_kind is not None):
            self.hits.append(hit)
            return Categorization(hit.category_id, merchant_name, "rule", 1.0, kind=hit.set_kind)

        # 1. Money movement: the bill of a card issuer, a remittance. Not a kind of spending.
        if amount < 0 and (
            descriptor.is_money_movement(merchant_raw or counterparty)
            or descriptor.is_money_movement(str(parsed["merchant"]))
        ):
            cat = self._category("Transfer")
            if cat:
                return Categorization(cat, merchant_name, "keyword", 1.0)

        # 2. The card issuer's own category, when it leaves no doubt.
        card = descriptor.card_category_choice(description, self._categories)
        if card is not None and card[1]:
            return Categorization(card[0], merchant_name, "card", 0.9)

        # 3. Merchant DB. Through an intermediary, only what was bought counts.
        via = descriptor.split(merchant_raw or counterparty or str(parsed["merchant"]))
        merchants = self._merchants
        if via.intermediary:
            merchants = [m for m in merchants if not descriptor.is_intermediary_name(m.name)]
        search_text = f"{normalized} {counterparty.lower()}"
        matched = _fuzzy_match_merchant(merchants, self._patterns, search_text)
        if matched:
            return Categorization(
                matched.default_category_id, matched.name, "merchant_db", 0.95, merchant_id=matched.id
            )

        # 4. The card issuer's category as a hint, when no merchant entry knows better.
        if card is not None:
            return Categorization(card[0], merchant_name, "card", 0.7)

        # 2a. TWINT with a person name is a transfer to a friend.
        if pm == "twint" and is_person_name(str(parsed["merchant"])):
            cat = self._category("Transfer")
            if cat:
                return Categorization(cat, merchant_name, "keyword", 0.95)

        # 2b. Incoming money: Salary first, then person-to-person and own deposits (which are not
        # income), then the Income default.
        if amount > 0:
            if "gehalt" in normalized or "lohn" in normalized:
                cat = self._category("Salary")
                if cat:
                    return Categorization(cat, merchant_name, "keyword", 0.9)
            elif is_person_name(merchant_name) or "einzahlung" in normalized:
                cat = self._category("Transfer")
                if cat:
                    return Categorization(cat, merchant_name, "keyword", 0.9)
            else:
                cat = self._category("Income")
                if cat:
                    return Categorization(cat, merchant_name, "keyword", 0.9)

        # 2c. "Verguetung" is an e-banking payment; without a counterparty it is just "Other".
        if "vergütung" in normalized or "vergutung" in normalized:
            if counterparty:
                merchant_name = counterparty
            else:
                cat = self._category("Other")
                if cat:
                    return Categorization(cat, "E-Banking Payment", "keyword", 0.5)

        # 2d. Direct keyword match for Swiss transaction types
        for keyword, cat_name in DIRECT_CATEGORY_MAP.items():
            if keyword in normalized:
                cat = self._category(cat_name)
                if cat:
                    return Categorization(cat, merchant_name, "keyword", 1.0)

        # 6. History: the same merchant was categorized before by a person, a rule or the card
        history = (
            await db.execute(
                select(Transaction.category_id, func.count().label("cnt"))
                .where(
                    and_(
                        Transaction.user_id == self.user_id,
                        Transaction.merchant == merchant_name,
                        Transaction.category_id.is_not(None),
                        # no source at all is an older hand-set line: a person's choice
                        or_(
                            Transaction.category_source.is_(None),
                            Transaction.category_source.in_(TRUSTED_SOURCES),
                        ),
                        Transaction.status != "void",
                    )
                )
                .group_by(Transaction.category_id)
                .order_by(func.count().desc())
                .limit(1)
            )
        ).first()
        if history is not None and history.cnt >= 1:
            return Categorization(history.category_id, merchant_name, "history", 0.85)

        # 4. The user's classifier model
        cat_id, _cat_name, confidence = classifier.predict(self.user_id, merchant_name, description, amount)
        if cat_id and confidence >= CLASSIFIER_MIN_CONFIDENCE and self._fits_direction(cat_id, amount):
            return Categorization(cat_id, merchant_name, "classifier", float(confidence))

        # 5. Uncategorized: the optional AI step or manual review follows
        return Categorization(None, merchant_name, "unmatched", 0.0)


async def categorize_transaction(
    db: AsyncSession,
    user_id: str,
    description: str,
    amount: Decimal | float,
    counterparty: str = "",
    payment_method: str = "",
) -> tuple[str | None, str, str, float]:
    """One-off categorization: `(category_id, merchant_name, method, confidence)`."""
    categorizer = await Categorizer.load(db, user_id)
    result = await categorizer.categorize(
        db,
        description=description,
        amount=Decimal(str(amount)),
        counterparty=counterparty,
        payment_method=payment_method,
    )
    return result.category_id, result.merchant, result.method, result.confidence
