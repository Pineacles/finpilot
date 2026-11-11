"""Categorization rules (`categorization_rules`): validation, matching and CRUD.

A rule matches one text field of a line (`description`, `merchant_raw`, `counterparty_name` or
`counterparty_iban`) and may be limited to an account and an amount range. It sets a category
and/or a transaction kind (for example an own savings account's IBAN becomes `transfer`).
Rules whose `merchant_id` is set are the legacy merchant patterns (see `merchant_patterns`).

Regular expressions come from users and agents, so they are limited: at most 100 characters, no
back references and no nested quantifiers such as `(a+)+`, and they run against at most 500
characters of the field. The static checks cannot catch every catastrophic pattern, so the real
guard is a hard time limit on every match (the `regex` module's timeout): a rule that exceeds it
is switched off after repeated timeouts (`enabled = false`, `disabled_reason = 'regex_timeout'`) and
shows in the review queue. Evaluation runs in a worker thread, never on the event loop.
"""

from __future__ import annotations

import re
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal

import regex
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock
from app.core.errors import Invalid
from app.models.account import Account
from app.models.categorization import CategorizationRule, Category, Merchant
from app.models.enums import MatchField, MatchType, RuleAuthor, TransactionKind
from app.services.ownership import check_owned, get_owned

PATTERN_MAX = 255
REGEX_MAX = 100  # a regular expression this long is already a program
REGEX_TIMEOUT_S = 0.05  # per match
TIMEOUT_REASON = "regex_timeout"
TEXT_MAX = 500
_BACKREFERENCE = re.compile(r"\\[1-9]|\(\?P=|\(\?\(")
_NESTED_QUANTIFIER = re.compile(r"\((?:[^()\\]|\\.)*[+*](?:[^()\\]|\\.)*\)\s*(?:[+*]|\{\d)")


def validate_pattern(match_type: str, pattern: str) -> str:
    """The cleaned pattern, or `Invalid` when it is empty, too long or an unsafe regular expression."""
    cleaned = pattern.strip()
    if not cleaned:
        raise Invalid("A rule needs a pattern")
    if len(cleaned) > PATTERN_MAX:
        raise Invalid(f"A rule pattern can have at most {PATTERN_MAX} characters")
    if match_type == MatchType.REGEX.value:
        if len(cleaned) > REGEX_MAX:
            raise Invalid(f"A regular expression can have at most {REGEX_MAX} characters")
        if _BACKREFERENCE.search(cleaned) or _NESTED_QUANTIFIER.search(cleaned):
            raise Invalid("This regular expression is not allowed (back references and nested repeats)")
        try:
            regex.compile(cleaned)
        except regex.error as exc:
            raise Invalid(f"Invalid regular expression: {exc}") from exc
    return cleaned


@dataclass(frozen=True, slots=True)
class RuleInput:
    """The fields of a line a rule can look at."""

    description: str = ""
    merchant_raw: str | None = None
    counterparty_name: str | None = None
    counterparty_iban: str | None = None
    amount: Decimal = Decimal(0)
    account_id: str | None = None


def _field_text(rule: CategorizationRule, data: RuleInput) -> str:
    value = {
        MatchField.DESCRIPTION.value: data.description,
        MatchField.MERCHANT_RAW.value: data.merchant_raw,
        MatchField.COUNTERPARTY_NAME.value: data.counterparty_name,
        MatchField.COUNTERPARTY_IBAN.value: data.counterparty_iban,
    }.get(rule.match_field)
    return (value or "")[:TEXT_MAX]


class RuleTimeout(Exception):
    """A regular expression ran past its time limit."""


def _text_matches(match_type: str, pattern: str, text: str) -> bool:
    if match_type == MatchType.REGEX.value:
        try:
            return (
                regex.search(pattern, text, flags=regex.IGNORECASE, timeout=REGEX_TIMEOUT_S, concurrent=True)
                is not None
            )
        except TimeoutError as exc:
            raise RuleTimeout from exc
        except regex.error:
            return False
    left, right = text.casefold(), pattern.casefold()
    if match_type == MatchType.EQUALS.value:
        return left == right
    if match_type == MatchType.PREFIX.value:
        return left.startswith(right)
    return right in left


def rule_matches(rule: CategorizationRule, data: RuleInput) -> bool:
    if rule.account_id is not None and rule.account_id != data.account_id:
        return False
    if rule.amount_min is not None and data.amount < rule.amount_min:
        return False
    if rule.amount_max is not None and data.amount > rule.amount_max:
        return False
    text = _field_text(rule, data)
    return bool(text) and _text_matches(rule.match_type, rule.pattern, text)


def first_match(
    rules: Iterable[CategorizationRule], data: RuleInput, timed_out: list[CategorizationRule] | None = None
) -> CategorizationRule | None:
    """The first rule (the caller passes them in priority order) that matches. A rule that runs
    past its time limit is skipped and appended to `timed_out` for the caller to switch off."""
    for rule in rules:
        try:
            if rule_matches(rule, data):
                return rule
        except RuleTimeout:
            if timed_out is not None:
                timed_out.append(rule)
    return None


REGEX_TIMEOUT_STRIKES = 3  # timeouts inside the window that switch a rule off
STRIKE_WINDOW_S = 3600.0
_strikes: dict[str, list[float]] = {}
_disabled_ids: set[str] = set()


def register_timeout(rule: CategorizationRule, now: float | None = None) -> bool:
    """Count one timeout of `rule`; at `REGEX_TIMEOUT_STRIKES` within `STRIKE_WINDOW_S` the rule is
    switched off (`disable_slow`) and True is returned. A single slow match, for example on a busy
    machine, does not cost the user a rule."""
    moment = time.monotonic() if now is None else now
    strikes = [t for t in _strikes.get(rule.id, []) if moment - t <= STRIKE_WINDOW_S]
    strikes.append(moment)
    _strikes[rule.id] = strikes
    if len(strikes) < REGEX_TIMEOUT_STRIKES:
        return False
    disable_slow(rule)
    return True


def disable_slow(rule: CategorizationRule) -> None:
    """Switch a rule off after repeated timeouts; the review queue lists it. The id is remembered
    process-wide so `persist_disabled` can write it again after a rolled-back savepoint."""
    rule.enabled = False
    rule.disabled_reason = TIMEOUT_REASON
    _disabled_ids.add(rule.id)


async def persist_disabled(db: AsyncSession) -> int:
    """Write every disable decided so far with its own UPDATE. The attribute change made by
    `disable_slow` lives in the session and is undone when the savepoint it happened in rolls back
    (a failed statement of an import); calling this after the savepoint keeps the decision."""
    if not _disabled_ids:
        return 0
    ids = sorted(_disabled_ids)
    result = await db.execute(
        update(CategorizationRule)
        .where(CategorizationRule.id.in_(ids), CategorizationRule.enabled.is_(True))
        .values(enabled=False, disabled_reason=TIMEOUT_REASON)
        .execution_options(synchronize_session="fetch")
    )
    _disabled_ids.difference_update(ids)
    return int(result.rowcount or 0)


async def list_rules(
    db: AsyncSession, user_id: str, *, standalone_only: bool = False
) -> list[CategorizationRule]:
    """The user's rules, lower priority number first. `standalone_only` leaves out the merchant patterns."""
    stmt = select(CategorizationRule).where(CategorizationRule.user_id == user_id)
    if standalone_only:
        stmt = stmt.where(CategorizationRule.enabled)
        stmt = stmt.where(CategorizationRule.merchant_id.is_(None))
    stmt = stmt.order_by(CategorizationRule.priority, CategorizationRule.created_at, CategorizationRule.id)
    return list((await db.execute(stmt)).scalars().all())


async def create_rule(
    db: AsyncSession,
    user_id: str,
    *,
    match_field: str,
    match_type: str,
    pattern: str,
    category_id: str | None = None,
    merchant_id: str | None = None,
    set_kind: str | None = None,
    account_id: str | None = None,
    amount_min: Decimal | None = None,
    amount_max: Decimal | None = None,
    priority: int = 100,
    created_by: str = RuleAuthor.USER.value,
) -> CategorizationRule:
    """Create a rule. Every id from the client is checked to belong to `user_id`."""
    if match_field not in {m.value for m in MatchField} or match_type not in {m.value for m in MatchType}:
        raise Invalid("Unknown rule match field or type")
    if set_kind is not None and set_kind not in {k.value for k in TransactionKind}:
        raise Invalid("Unknown transaction kind")
    if category_id is None and set_kind is None and merchant_id is None:
        raise Invalid("A rule must set a category, a kind or a merchant")
    await check_owned(db, Category, user_id, category_id)
    await check_owned(db, Merchant, user_id, merchant_id)
    await check_owned(db, Account, user_id, account_id)
    rule = CategorizationRule(
        user_id=user_id,
        merchant_id=merchant_id,
        category_id=category_id,
        set_kind=set_kind,
        match_field=match_field,
        match_type=match_type,
        pattern=validate_pattern(match_type, pattern),
        account_id=account_id,
        amount_min=amount_min,
        amount_max=amount_max,
        priority=priority,
        created_by=created_by,
    )
    db.add(rule)
    await db.flush()
    return rule


async def delete_rule(db: AsyncSession, user_id: str, rule_id: str) -> None:
    rule = await get_owned(db, CategorizationRule, user_id, rule_id)
    await db.execute(
        delete(CategorizationRule).where(
            CategorizationRule.id == rule.id, CategorizationRule.user_id == user_id
        )
    )


def record_hits(rules: Sequence[CategorizationRule]) -> None:
    """Count a hit on each rule that categorized a line."""
    now = clock.utcnow()
    for rule in rules:
        rule.hit_count = (rule.hit_count or 0) + 1
        rule.last_hit_at = now
