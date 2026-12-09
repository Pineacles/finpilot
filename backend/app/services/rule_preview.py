"""What a categorization rule would catch, the strict counterparty gate, applying a rule to old
rows, and rule suggestions for the uncategorized lines.

A rule is a draft first: `preview` runs it over the user's lines (read only) and splits the lines it
matches into

- `uncategorized`: no category yet,
- `auto`: a category a rule, the merchant database, the history or a model chose,
- `hand_set`: a category a person (or the assistant on a person's yes) chose, or a trip: NEVER changed,
- `other_kinds`: transfers, settlements and adjustments: never changed.

`gate` refuses a rule that names a payment channel (see `rule_gate`) or catches more different
receivers than `settings.RULE_MAX_COUNTERPARTIES`. `apply_rule` is a separate step after the rule is
saved: it files the uncategorized and, unless told otherwise, the auto-categorized lines under the
rule's category, with an audit row per line and one undo token. The caller passes the `diff_hash` of
the preview it showed; if a line changed since, nothing is written (409).

Matching reuses `rules.rule_matches`, the same code the import runs, so a preview is what a later
import would do. Evaluation runs in a worker thread (regular expressions have a hard time limit).
"""

from __future__ import annotations

import asyncio
import datetime as dt
import functools
import hashlib
import json
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.errors import Conflict, Invalid
from app.models.categorization import CategorizationRule, Category, Merchant
from app.models.enums import CategorySource, MatchField
from app.models.ledger import Transaction
from app.schemas.rule_tools import (
    ApplyResult,
    Counterparty,
    PreviewCounts,
    PreviewRow,
    RuleDraft,
    RulePreview,
    RuleProposal,
    RuleSuggestions,
)
from app.services import audit, descriptor, rule_gate, rules
from app.services.actor import Actor
from app.services.agent import undo
from app.services.categorization import exact_pattern_match
from app.services.merchant_patterns import load_patterns
from app.services.ownership import get_owned

SAMPLE_DEFAULT = 5
SAMPLE_MAX = 20
MAX_APPLY = 1000  # lines one apply may change; a rule for one merchant is far below
HAND_SET = frozenset({CategorySource.USER.value, CategorySource.AGENT.value, CategorySource.TRIP.value})
UNCATEGORIZED, AUTO, HAND, OTHER = "uncategorized", "auto", "hand_set", "other_kinds"


@dataclass(frozen=True, slots=True)
class Row:
    """The columns of one line a rule can look at, plus what decides whether it may change."""

    id: str
    date: dt.date
    kind: str
    amount: Decimal
    currency: str
    account_id: str
    merchant: str
    merchant_raw: str | None
    description: str
    counterparty_name: str | None
    counterparty_iban: str | None
    category_id: str | None
    category_source: str | None

    @property
    def label(self) -> str:
        return self.counterparty_name or self.merchant_raw or self.merchant

    def klass(self) -> str:
        if self.kind != "regular":
            return OTHER
        if self.category_id is None:
            return UNCATEGORIZED
        if self.category_source is None or self.category_source in HAND_SET:
            return HAND  # an unknown source is treated as a person's choice: safer
        return AUTO

    def key(self, field_name: str) -> str:
        """The receiver this line belongs to (the IBAN for an IBAN rule)."""
        if field_name == MatchField.COUNTERPARTY_IBAN.value:
            return (self.counterparty_iban or "").replace(" ", "").upper()
        return rule_gate.counterparty_key(self.counterparty_name, self.merchant_raw, self.merchant)


async def load_rows(db: AsyncSession, user_id: str) -> list[Row]:
    """Every not-deleted line of the user (columns only)."""
    cols = (
        Transaction.id,
        Transaction.date,
        Transaction.kind,
        Transaction.amount,
        Transaction.currency,
        Transaction.account_id,
        Transaction.merchant,
        Transaction.merchant_raw,
        Transaction.description,
        Transaction.counterparty_name,
        Transaction.counterparty_iban,
        Transaction.category_id,
        Transaction.category_source,
    )
    result = await db.execute(
        select(*cols)
        .where(Transaction.user_id == user_id, Transaction.status != "void")
        .order_by(Transaction.date.desc(), Transaction.id)
    )
    return [Row(*r) for r in result.all()]


def _rule_of(draft: RuleDraft) -> CategorizationRule:
    """A transient rule (never added to a session) so `rules.rule_matches` can run on it."""
    return CategorizationRule(
        match_field=draft.match_field,
        match_type=draft.match_type,
        pattern=draft.pattern.strip(),
        account_id=draft.account_id,
        amount_min=draft.amount_min,
        amount_max=draft.amount_max,
    )


def _data(row: Row) -> rules.RuleInput:
    return rules.RuleInput(
        description=row.description,
        merchant_raw=row.merchant_raw,
        counterparty_name=row.counterparty_name,
        counterparty_iban=row.counterparty_iban,
        amount=row.amount,
        account_id=row.account_id,
    )


MATCH_BUDGET_S = 2.0  # all matching of one request, however many drafts and lines
MATCH_WORKERS = 2  # threads for all matching in this process (not the default asyncio pool)


_EXECUTOR = ThreadPoolExecutor(max_workers=MATCH_WORKERS, thread_name_prefix="rule-match")
_locks: dict[tuple[int, str], asyncio.Lock] = {}


async def run_matching[T](user_id: str, fn: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """Run CPU-bound matching on the small dedicated executor, one at a time per user, so one key
    cannot occupy every worker (or the default asyncio pool the rest of the API uses)."""
    key = (id(asyncio.get_running_loop()), user_id)
    if len(_locks) > 1000:
        for k in [k for k, lock in _locks.items() if not lock.locked()]:
            del _locks[k]
    lock = _locks.setdefault(key, asyncio.Lock())
    async with lock:
        return await asyncio.get_running_loop().run_in_executor(
            _EXECUTOR, functools.partial(fn, *args, **kwargs)
        )


class MatchTimeout(Exception):
    """A pattern ran past its time limit, or the request used up its matching budget. Callers fail
    CLOSED: a rule that could not be measured is never treated as one that matches nothing."""


class Budget:
    """A wall-clock allowance shared by every `match_rows` call of one request."""

    def __init__(self, seconds: float | None = None) -> None:
        self.deadline = time.monotonic() + (MATCH_BUDGET_S if seconds is None else seconds)

    def check(self) -> None:
        if time.monotonic() > self.deadline:
            raise MatchTimeout("matching took too long")


def match_rows(rows: Sequence[Row], draft: RuleDraft, budget: Budget | None = None) -> list[Row]:
    """The lines the draft matches. Raises `MatchTimeout` when a regular expression runs out of time
    or the budget is spent (never "matches nothing"). Call it off the event loop (`asyncio.to_thread`)."""
    rule = _rule_of(draft)
    budget = budget or Budget()
    out: list[Row] = []
    for n, row in enumerate(rows):
        if n % 16 == 0:
            budget.check()
        try:
            if rules.rule_matches(rule, _data(row)):
                out.append(row)
        except rules.RuleTimeout as exc:
            raise MatchTimeout("a pattern is too slow to evaluate") from exc
    budget.check()
    return out


@dataclass(slots=True)
class Gate:
    problems: list[rule_gate.Problem] = field(default_factory=list)
    counterparties: list[Counterparty] = field(default_factory=list)
    max_counterparties: int = 1

    @property
    def distinct(self) -> int:
        return len(self.counterparties)

    @property
    def refused(self) -> bool:
        return bool(self.problems) or self.distinct > self.max_counterparties

    def messages(self) -> list[str]:
        out = [p.message for p in self.problems]
        if self.distinct > self.max_counterparties:
            names = ", ".join(f"'{c.name}' ({c.rows})" for c in self.counterparties[:5])
            out.append(
                f"This rule would catch {self.distinct} different receivers ({names}"
                f"{', ...' if self.distinct > 5 else ''}); at most {self.max_counterparties} is allowed. "
                "Make the pattern name one receiver (its exact name or IBAN)"
            )
        return out


def counterparties_of(matched: Sequence[Row], field_name: str) -> list[Counterparty]:
    counts: Counter[str] = Counter()
    names: dict[str, Counter[str]] = defaultdict(Counter)
    # a line with no usable name counts as its own receiver
    keys = [row.key(field_name) or f"?{row.label}" for row in matched]
    # One merchant text cut off at two lengths is one receiver; an IBAN is never a cut-off text.
    fold = (
        {k: k for k in keys}
        if field_name == MatchField.COUNTERPARTY_IBAN.value
        else rule_gate.merge_cuts(list(dict.fromkeys(keys)))
    )
    for row, raw in zip(matched, keys, strict=True):
        key = fold[raw]
        counts[key] += 1
        names[key][row.label] += 1
    return [
        Counterparty(name=names[key].most_common(1)[0][0], rows=n)
        for key, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    ]


def gate_of(
    rows: Sequence[Row],
    draft: RuleDraft,
    *,
    matched: Sequence[Row] | None = None,
    budget: Budget | None = None,
) -> Gate:
    gate = Gate(
        problems=rule_gate.pattern_problems(draft.match_field, draft.match_type, draft.pattern),
        max_counterparties=max(1, settings.RULE_MAX_COUNTERPARTIES),
    )
    if gate.problems:
        return gate
    hit = match_rows(rows, draft, budget) if matched is None else matched
    gate.counterparties = counterparties_of(hit, draft.match_field)
    return gate


async def enforce(
    db: AsyncSession,
    user_id: str,
    *,
    match_field: str,
    match_type: str,
    pattern: str,
    account_id: str | None,
    amount_min: Decimal | None,
    amount_max: Decimal | None,
) -> None:
    """Raise `Invalid` (400) with a clear message when the rule is too broad to save."""
    draft = RuleDraft(
        match_field=match_field,
        match_type=match_type,
        pattern=pattern,
        account_id=account_id,
        amount_min=amount_min,
        amount_max=amount_max,
    )
    rules.validate_pattern(draft.match_type, draft.pattern)
    static = rule_gate.pattern_problems(draft.match_field, draft.match_type, draft.pattern)
    if static:
        raise Invalid("Rule refused: " + "; ".join(p.message for p in static))
    rows = await load_rows(db, user_id)
    try:
        gate = await run_matching(user_id, gate_of, rows, draft)
    except MatchTimeout as exc:
        raise Invalid(
            f"Rule refused: it could not be checked in time ({exc}); use a simpler pattern"
        ) from exc
    if gate.refused:
        raise Invalid("Rule refused: " + "; ".join(gate.messages()))


# --- preview ---------------------------------------------------------------------------------


def _hash(category_id: str, changing: Sequence[Row]) -> str:
    payload = [category_id, sorted([r.id, r.category_id, r.category_source] for r in changing)]
    return hashlib.sha256(json.dumps(payload, separators=(",", ":")).encode()).hexdigest()


def _view(row: Row, names: dict[str, str]) -> PreviewRow:
    return PreviewRow(
        id=row.id,
        date=row.date,
        merchant=row.label,
        amount=row.amount,
        currency=row.currency,
        category_id=row.category_id,
        category_name=names.get(row.category_id or ""),
        category_source=row.category_source,
    )


def _refused(message: str, category_id: str | None, include_auto: bool, names: dict[str, str]) -> RulePreview:
    return RulePreview(
        allowed=False,
        problems=[message],
        max_counterparties=max(1, settings.RULE_MAX_COUNTERPARTIES),
        counterparty_count=0,
        counterparties=[],
        counts=PreviewCounts(
            matched=0,
            uncategorized=0,
            auto_categorized=0,
            hand_set=0,
            other_kinds=0,
            already_in_category=0,
            would_change=0,
        ),
        samples={UNCATEGORIZED: [], AUTO: [], HAND: []},
        category_id=category_id,
        category_name=names.get(category_id or ""),
        include_auto=include_auto,
        diff_hash=None,
        note="This rule could not be measured, so it is refused.",
    )


def build_preview(
    rows: Sequence[Row],
    draft: RuleDraft,
    names: dict[str, str],
    *,
    category_id: str | None,
    include_auto: bool,
    sample: int,
    budget: Budget | None = None,
) -> RulePreview:
    return build_preview_ids(
        rows, draft, names, category_id=category_id, include_auto=include_auto, sample=sample, budget=budget
    )[0]


def build_preview_ids(
    rows: Sequence[Row],
    draft: RuleDraft,
    names: dict[str, str],
    *,
    category_id: str | None,
    include_auto: bool,
    sample: int,
    budget: Budget | None = None,
) -> tuple[RulePreview, list[str]]:
    """The preview and the exact line ids its `diff_hash` covers (what apply writes, and nothing else).
    Never raises for a bad or slow pattern: it answers `allowed=False`, no hash, no ids (fail closed)."""
    try:
        rules.validate_pattern(draft.match_type, draft.pattern)
    except Invalid as exc:
        return _refused(f"Invalid pattern: {exc.message}", category_id, include_auto, names), []
    static = rule_gate.pattern_problems(draft.match_field, draft.match_type, draft.pattern)
    try:
        matched = [] if static else match_rows(rows, draft, budget)
    except MatchTimeout as exc:
        return _refused(
            f"The rule could not be checked in time ({exc}); use a simpler pattern",
            category_id,
            include_auto,
            names,
        ), []
    gate = gate_of(rows, draft, matched=matched)
    groups: dict[str, list[Row]] = {UNCATEGORIZED: [], AUTO: [], HAND: [], OTHER: []}
    for row in matched:
        groups[row.klass()].append(row)
    already = [r for r in groups[AUTO] if category_id is not None and r.category_id == category_id]
    changing = list(groups[UNCATEGORIZED])
    if include_auto:
        changing += [r for r in groups[AUTO] if r.category_id != category_id]
    counts = PreviewCounts(
        matched=len(matched),
        uncategorized=len(groups[UNCATEGORIZED]),
        auto_categorized=len(groups[AUTO]),
        hand_set=len(groups[HAND]),
        other_kinds=len(groups[OTHER]),
        already_in_category=len(already),
        would_change=len(changing) if category_id is not None else 0,
    )
    hashed = category_id is not None and not gate.refused
    preview = RulePreview(
        allowed=not gate.refused,
        problems=gate.messages(),
        max_counterparties=gate.max_counterparties,
        counterparties=gate.counterparties[:10],
        counterparty_count=gate.distinct,
        counts=counts,
        samples={k: [_view(r, names) for r in v[:sample]] for k, v in groups.items() if k != OTHER},
        category_id=category_id,
        category_name=names.get(category_id or ""),
        include_auto=include_auto,
        diff_hash=_hash(category_id, changing) if hashed and category_id is not None else None,
        note=(
            "Lines with a hand-set category (yours, or set by the assistant on your yes) are never changed. "
            "Saving a rule changes nothing in old lines; applying it is a separate step."
        ),
    )
    return preview, [r.id for r in changing] if hashed else []


async def category_names(db: AsyncSession, user_id: str) -> dict[str, str]:
    return {
        cid: name
        for cid, name in (
            await db.execute(select(Category.id, Category.name).where(Category.user_id == user_id))
        ).all()
    }


async def draft_of_rule(db: AsyncSession, user_id: str, rule_id: str) -> tuple[RuleDraft, CategorizationRule]:
    rule = await get_owned(db, CategorizationRule, user_id, rule_id)
    if rule.merchant_id is not None:
        raise Invalid("This is a merchant pattern; preview a standalone rule")
    return (
        RuleDraft(
            match_field=rule.match_field,
            match_type=rule.match_type,
            pattern=rule.pattern,
            account_id=rule.account_id,
            amount_min=rule.amount_min,
            amount_max=rule.amount_max,
        ),
        rule,
    )


async def preview(
    db: AsyncSession,
    user_id: str,
    draft: RuleDraft,
    *,
    category_id: str | None,
    include_auto: bool = True,
    sample: int = SAMPLE_DEFAULT,
) -> RulePreview:
    """Read only: what `draft` would catch among the user's lines."""
    if category_id is not None:
        await get_owned(db, Category, user_id, category_id)
    if draft.account_id is not None:
        from app.models.account import Account

        await get_owned(db, Account, user_id, draft.account_id)
    rows = await load_rows(db, user_id)
    names = await category_names(db, user_id)
    return await run_matching(
        user_id,
        build_preview,
        rows,
        draft,
        names,
        category_id=category_id,
        include_auto=include_auto,
        sample=max(0, min(sample, SAMPLE_MAX)),
    )


# --- apply to old rows -----------------------------------------------------------------------

APPLY_FIELDS = ("category_id", "category_source")


async def apply_rule(
    db: AsyncSession, actor: Actor, rule_id: str, *, diff_hash: str, include_auto: bool = True
) -> ApplyResult:
    """File the old lines a saved rule matches under its category (uncategorized, and auto-categorized
    unless `include_auto` is false). Hand-set lines are never touched. `diff_hash` is the one the
    preview returned for this category: when the lines changed since, nothing is written (409)."""
    draft, rule = await draft_of_rule(db, actor.user_id, rule_id)
    if rule.category_id is None:
        raise Invalid("This rule sets no category, so there is nothing to apply")
    if not rule.enabled:
        raise Conflict("This rule is switched off; switch it on before applying it")
    rows = await load_rows(db, actor.user_id)
    names = await category_names(db, actor.user_id)
    pv, ids = await run_matching(
        actor.user_id,
        build_preview_ids,
        rows,
        draft,
        names,
        category_id=rule.category_id,
        include_auto=include_auto,
        sample=0,
    )
    if not pv.allowed or pv.diff_hash is None:
        raise Conflict(
            "This rule is too broad or could not be checked, so nothing was changed: "
            + "; ".join(pv.problems)
        )
    if pv.diff_hash != diff_hash:
        raise Conflict(
            "The lines this rule would change are not the ones previewed (something changed, or the "
            "category or scope differs). Preview again and confirm again"
        )
    # exactly the lines the verified hash covers, not a second matching pass
    wanted = set(ids)
    target = [r for r in rows if r.id in wanted]
    if len(target) > MAX_APPLY:
        raise Invalid(f"This would change {len(target)} lines; the limit is {MAX_APPLY} per apply")
    locked = {
        t.id: t
        for t in (
            await db.execute(
                select(Transaction)
                .where(Transaction.user_id == actor.user_id, Transaction.id.in_([r.id for r in target]))
                .with_for_update()
            )
        )
        .scalars()
        .all()
    }
    steps: list[dict[str, Any]] = []
    audit_ids: list[int] = []
    for row in sorted(target, key=lambda r: r.id):
        txn = locked.get(row.id)
        if txn is None or txn.status == "void" or txn.kind != "regular":
            continue
        if (txn.category_id, txn.category_source) != (row.category_id, row.category_source):
            raise Conflict("A line changed while the rule was applied; preview again")
        before_state = undo.state_of(undo.TRANSACTION, txn, undo.CATEGORY_FIELDS)
        before = audit.snapshot(txn, APPLY_FIELDS)
        txn.category_id = rule.category_id
        txn.category_source = CategorySource.RULE.value
        txn.category_confidence = None
        steps.append(
            undo.changed_entry(
                undo.TRANSACTION,
                txn.id,
                before_state,
                undo.state_of(undo.TRANSACTION, txn, undo.CATEGORY_FIELDS),
            )
        )
        diff_before, diff_after = audit.changed(before, audit.snapshot(txn, APPLY_FIELDS))
        entry = await audit.record_for_actor(
            db,
            actor,
            "transaction.rule_apply",
            entity_type="transaction",
            entity_id=txn.id,
            before=diff_before,
            after={**diff_after, "rule_id": rule.id},
        )
        audit_ids.append(entry.id)
    rule.hit_count = (rule.hit_count or 0) + len(steps)
    await db.flush()
    return ApplyResult(
        rule_id=rule.id,
        category_id=rule.category_id,
        category_name=names.get(rule.category_id),
        updated=len(steps),
        skipped_hand_set=pv.counts.hand_set,
        already_in_category=pv.counts.already_in_category,
        audit_ids=audit_ids,
        undo_token=await undo.record(db, actor, "rule.apply", steps),
    )


# --- suggestions -----------------------------------------------------------------------------

MIN_HISTORY_ROWS = 2
AGREE = 0.8


def _history(group_key: str, categorized: dict[str, Counter[str]]) -> tuple[Counter[str], int]:
    counter = categorized.get(group_key, Counter())
    return counter, sum(counter.values())


async def suggest(
    db: AsyncSession,
    user_id: str,
    *,
    limit: int,
    offset: int,
    min_rows: int = 1,
    sample: int = 3,
) -> RuleSuggestions:
    """One proposed rule per receiver among the uncategorized lines, most lines first.

    The category comes from (1) the merchant database (a merchant whose pattern appears in the name)
    and (2) lines of the same receiver the user or the assistant categorized by hand (automatic
    categories are not evidence: they are what is being fixed). They agree: `high`. One source:
    `medium`. Nothing, or the lines of that receiver are split between categories: `unsure`, with no
    category chosen and the candidates listed."""
    rows = await load_rows(db, user_id)
    names = await category_names(db, user_id)
    merchants = list((await db.execute(select(Merchant).where(Merchant.user_id == user_id))).scalars().all())
    patterns = await load_patterns(db, user_id, [m.id for m in merchants])
    return await run_matching(
        user_id, _suggest, rows, names, merchants, patterns, limit, offset, min_rows, sample
    )


def _group_rule(
    members: list[Row], rows: Sequence[Row] | None = None, budget: Budget | None = None
) -> tuple[RuleDraft | None, str]:
    """The strictest rule that covers the receiver's lines, or None and why not.

    One receiver often has several spellings ("GOOGLE *Photo Vault Plus", "Google Photo Vault Plus").
    What they share at the start can be the intermediary alone ("Google"), which would catch every
    other purchase made through it. So with `rows` (all of the user's lines) a wider pattern is
    only proposed when it catches this receiver and no other; else the rule names the commonest
    spelling exactly."""
    iban = {m.counterparty_iban.replace(" ", "").upper() for m in members if m.counterparty_iban}
    if (
        len(iban) == 1
        and all(m.counterparty_iban for m in members)
        and len(next(iter(iban))) >= rule_gate.IBAN_MIN
    ):
        return (
            RuleDraft(match_field="counterparty_iban", match_type="equals", pattern=next(iter(iban))),
            "IBAN",
        )
    own_key = members[0].key("counterparty_name") if members else ""

    def only_this_receiver(draft: RuleDraft) -> bool:
        if rows is None:
            return True
        try:
            matched = match_rows(rows, draft, budget)
        except MatchTimeout:
            return False
        return bool(matched) and all(r.key("counterparty_name") == own_key for r in matched)

    for field_name, getter in (
        ("counterparty_name", lambda m: m.counterparty_name),
        ("merchant_raw", lambda m: m.merchant_raw),
    ):
        values = Counter((getter(m) or "").strip() for m in members)
        values.pop("", None)
        if not values or sum(values.values()) < len(members):
            continue
        top = values.most_common(1)[0][0]
        if len(values) == 1:
            return RuleDraft(match_field=field_name, match_type="equals", pattern=top), field_name
        wider: list[RuleDraft] = []
        prefix = _common_prefix(list(values)).strip(" -,.*/")
        if len(prefix) >= 4 and rule_gate.distinctive_words(prefix):
            wider.append(RuleDraft(match_field=field_name, match_type="prefix", pattern=prefix))
        # The same purchase behind differently written intermediaries: what was bought is shared.
        bought = {descriptor.split(v).merchant.casefold() for v in values}
        if len(bought) == 1:
            shared = descriptor.split(top).merchant
            if len(shared) >= 4 and rule_gate.distinctive_words(shared):
                wider.append(RuleDraft(match_field=field_name, match_type="contains", pattern=shared))
        for draft in wider:
            if only_this_receiver(draft):
                return draft, field_name
        return RuleDraft(match_field=field_name, match_type="equals", pattern=top), field_name
    return None, ""


def _common_prefix(items: list[str]) -> str:
    first, last = min(items, key=str.casefold), max(items, key=str.casefold)
    n = 0
    while n < min(len(first), len(last)) and first[n].casefold() == last[n].casefold():
        n += 1
    cut = first[:n]
    if n < len(first) or n < len(last):
        cut = cut.rsplit(" ", 1)[0] if " " in cut else cut  # whole words
    return cut


def _suggest(
    rows: list[Row],
    names: dict[str, str],
    merchants: list[Merchant],
    patterns: dict[str, list[str]],
    limit: int,
    offset: int,
    min_rows: int,
    sample: int,
) -> RuleSuggestions:
    todo = [r for r in rows if r.klass() == UNCATEGORIZED]
    groups: dict[str, list[Row]] = defaultdict(list)
    unattributable = 0
    for row in todo:
        key = row.key("counterparty_name")
        if not key:
            unattributable += 1
            continue
        groups[key].append(row)
    categorized: dict[str, Counter[str]] = defaultdict(Counter)
    for row in rows:
        if row.klass() == HAND and row.category_source in (
            CategorySource.USER.value,
            CategorySource.AGENT.value,
        ):
            key = row.key("counterparty_name")
            if key and row.category_id is not None:
                categorized[key][row.category_id] += 1
    ordered = sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    ordered = [(k, v) for k, v in ordered if len(v) >= min_rows]
    proposals: list[RuleProposal] = []
    budget = Budget()
    for key, members in ordered[offset : offset + limit]:
        label = Counter(m.label for m in members).most_common(1)[0][0]
        draft, basis_field = _group_rule(members, rows, budget)
        evidence, evidence_rows = _history(key, categorized)
        guess_id: str | None = None
        basis: list[str] = []
        merchant = exact_pattern_match(merchants, patterns, key) if key else None
        merchant_cat = merchant.default_category_id if merchant is not None else None
        if merchant is not None and merchant_cat is not None:
            basis.append(f"merchant database: {merchant.name}")
        history_cat: str | None = None
        if evidence_rows >= MIN_HISTORY_ROWS:
            top_id, top_n = evidence.most_common(1)[0]
            if top_n / evidence_rows >= AGREE:
                history_cat = top_id
                basis.append(f"{top_n} of {evidence_rows} hand-categorized lines of this receiver are in it")
        if merchant_cat and history_cat and merchant_cat != history_cat:
            confidence = "unsure"
            basis.append("merchant database and history disagree")
        elif merchant_cat and history_cat:
            confidence, guess_id = "high", merchant_cat
        elif merchant_cat or history_cat:
            confidence, guess_id = "medium", merchant_cat or history_cat
        else:
            confidence = "unsure"
            basis.append("no merchant default and no categorized history")
        candidates = [
            Counterparty(name=names.get(cid, "?"), rows=n, id=cid)
            for cid, n in evidence.most_common(3)
            if cid in names
        ]
        if merchant_cat and merchant_cat in names and all(c.id != merchant_cat for c in candidates):
            candidates.append(Counterparty(name=names[merchant_cat], rows=0, id=merchant_cat))
        problems: list[str] = []
        pv: RulePreview | None = None
        if draft is None:
            problems.append("These lines have no receiver name or IBAN to write a strict rule on")
        else:
            pv = build_preview(
                rows, draft, names, category_id=guess_id, include_auto=True, sample=sample, budget=budget
            )
            problems = pv.problems
        proposals.append(
            RuleProposal(
                receiver=label,
                uncategorized_rows=len(members),
                total=_totals(members),
                first_date=min(m.date for m in members),
                last_date=max(m.date for m in members),
                category_id=guess_id,
                category_name=names.get(guess_id or ""),
                confidence=confidence,
                basis=basis,
                candidates=candidates,
                rule=draft,
                rule_basis=basis_field or None,
                rule_ok=draft is not None and not problems and guess_id is not None,
                problems=problems,
                covers_all_rows=draft is not None
                and pv is not None
                and pv.allowed
                and _covers(members, draft, budget),
                preview=pv,
                sample=[_view(m, names) for m in members[:sample]],
            )
        )
    return RuleSuggestions(
        uncategorized_total=len(todo),
        unattributable_rows=unattributable,
        receivers=len(ordered),
        scope="regular lines that are not deleted; transfers and settlements are left out",
        items=proposals,
        offset=offset,
        limit=limit,
        next_offset=offset + limit if offset + limit < len(ordered) else None,
    )


def _covers(members: Sequence[Row], draft: RuleDraft, budget: Budget) -> bool:
    try:
        return len(match_rows(members, draft, budget)) == len(members)
    except MatchTimeout:
        return False


def _totals(members: Sequence[Row]) -> dict[str, Decimal]:
    totals: dict[str, Decimal] = defaultdict(Decimal)
    for m in members:
        totals[m.currency] += m.amount
    return dict(totals)
