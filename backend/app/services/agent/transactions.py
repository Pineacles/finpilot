"""Agent writes on transactions: change one, add a manual cash row, categorize many, delete (soft).

Rules every function here follows, because the caller is an assistant:

- nothing commits: `services.agent.idempotency.run_once` commits the change, its audit rows and the
  stored answer together, and rolls all of it back when anything fails (all or nothing);
- every change writes an audit row with the agent key, the entity and the before/after of the
  changed fields (amounts and merchant names are in the diff on purpose, never in a log);
- a category (or notes) a person set is not overwritten unless `override_user` is true;
- delete is the soft delete of the dashboard: the row is voided, hidden from lists and stats,
  and can be restored from the review queue.
"""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Conflict, Invalid
from app.ingest.expire import DELETED_BY_USER
from app.models.account import Account
from app.models.categorization import Category
from app.models.enums import CategorySource, NotesSource, RuleAuthor
from app.models.ledger import Transaction
from app.schemas.agent import (
    AgentCategorize,
    AgentTransactionCreate,
    AgentTransactionUpdate,
    CategorizeResult,
    DeleteResult,
    RuleSpec,
    TransactionWrite,
)
from app.schemas.finance import TransactionCreate
from app.services import audit, rules, transaction_service
from app.services.actor import Actor
from app.services.agent import undo
from app.services.ownership import get_owned, get_owned_many

USER = CategorySource.USER.value
AGENT = CategorySource.AGENT.value
EDIT_FIELDS = ("merchant", "notes", "notes_source", "category_id", "category_source")
DELETE_FIELDS = ("status", "void_reason", "needs_review")
MESSAGE_IDS = 10  # ids named in an error message


def _ids(ids: Sequence[str]) -> str:
    shown = ", ".join(list(ids)[:MESSAGE_IDS])
    return shown + (f" and {len(ids) - MESSAGE_IDS} more" if len(ids) > MESSAGE_IDS else "")


async def _derived_spec(rows: Sequence[Transaction]) -> RuleSpec:
    """A rule that matches the raw merchant text the corrected rows share."""
    texts = {r.merchant_raw for r in rows}
    if len(texts) != 1 or None in texts:
        raise Invalid("create_rule: true needs rows with one shared raw merchant text; pass a rule instead")
    (text,) = texts
    assert text is not None
    return RuleSpec(match_field="merchant_raw", match_type="equals", pattern=text[: rules.PATTERN_MAX])


async def _create_rule(
    db: AsyncSession, actor: Actor, spec: bool | RuleSpec, rows: Sequence[Transaction], category_id: str
) -> tuple[str | None, dict[str, object] | None]:
    """The rule an agent correction may leave behind (so later imports file the same way), with the
    undo entry that switches it off again."""
    if spec is False:
        return None, None
    resolved = await _derived_spec(rows) if spec is True else spec
    rule = await rules.create_rule(
        db,
        actor.user_id,
        match_field=resolved.match_field,
        match_type=resolved.match_type,
        pattern=resolved.pattern,
        category_id=category_id,
        created_by=RuleAuthor.AGENT.value,
    )
    await audit.record_for_actor(
        db,
        actor,
        "rule.create",
        entity_type="categorization_rule",
        entity_id=rule.id,
        after={
            "match_field": rule.match_field,
            "match_type": rule.match_type,
            "pattern": rule.pattern,
            "category_id": category_id,
            "from": "correction",
        },
    )
    return rule.id, undo.entry(undo.RULE, rule.id, None, undo.state_of(undo.RULE, rule))


def _refuse_user_set(row: Transaction, body: AgentTransactionUpdate) -> None:
    if body.override_user:
        return
    changes_category = body.clears_category or (
        body.category_id is not None and body.category_id != row.category_id
    )
    if changes_category and row.category_id is not None and row.category_source == USER:
        raise Conflict(
            "The category of this transaction was set by the user; pass override_user=true to change it"
        )
    if body.notes is not None and body.notes != row.notes and row.notes and row.notes_source == USER:
        raise Conflict("The notes of this transaction were written by the user; pass override_user=true")


async def update_transaction(
    db: AsyncSession, actor: Actor, transaction_id: str, body: AgentTransactionUpdate
) -> TransactionWrite:
    row = await get_owned(db, Transaction, actor.user_id, transaction_id)
    if row.status == "void":
        raise Conflict("This transaction is deleted or expired; restore it before changing it")
    if body.category_id is not None:
        await get_owned(db, Category, actor.user_id, body.category_id)
    _refuse_user_set(row, body)
    before = audit.snapshot(row, EDIT_FIELDS)
    undo_before = undo.state_of(undo.TRANSACTION, row)
    if body.merchant is not None:
        row.merchant = body.merchant
    if body.notes is not None:
        row.notes = body.notes or None
        row.notes_source = NotesSource.AGENT.value if body.notes else None
    if body.clears_category:
        row.category_id = None
        row.category_source = None
        row.category_confidence = None
    elif body.category_id is not None and body.category_id != row.category_id:
        row.category_id = body.category_id
        row.category_source = AGENT
        row.category_confidence = None
    elif body.category_id is not None and row.category_source != USER:
        row.category_source = AGENT  # confirmed by the agent: later imports keep it
    after = audit.snapshot(row, EDIT_FIELDS)
    diff_before, diff_after = audit.changed(before, after)
    audit_id: int | None = None
    if diff_after:
        entry = await audit.record_for_actor(
            db,
            actor,
            "transaction.update",
            entity_type="transaction",
            entity_id=row.id,
            before=diff_before,
            after=diff_after,
        )
        audit_id = entry.id
    rule_id, rule_entry = await _create_rule(db, actor, body.create_rule, [row], body.category_id or "")
    await db.flush()
    steps: list[dict[str, object]] = []
    if diff_after:
        steps.append(
            undo.changed_entry(undo.TRANSACTION, row.id, undo_before, undo.state_of(undo.TRANSACTION, row))
        )
    if rule_entry is not None:
        steps.append(rule_entry)
    return TransactionWrite(
        transaction=await transaction_service.get_transaction(db, actor.user_id, row.id),
        changed=sorted(diff_after),
        rule_id=rule_id,
        audit_id=audit_id,
        undo_token=await undo.record(db, actor, "transaction.update", steps),
    )


async def create_transaction(
    db: AsyncSession, actor: Actor, body: AgentTransactionCreate
) -> TransactionWrite:
    account = await get_owned(db, Account, actor.user_id, body.account_id)
    if account.kind != "cash":
        raise Invalid("Manual entries are only allowed on cash accounts; other accounts fill from statements")
    currency = (body.currency or account.currency).upper()
    if currency != account.currency:
        raise Invalid(f"This account is in {account.currency}; the entry must use the same currency")
    created = await transaction_service.create_transaction(
        db,
        actor.user_id,
        TransactionCreate(
            account_id=account.id,
            date=body.date,
            merchant=body.merchant,
            amount=body.amount,
            currency=currency,
            category_id=body.category_id,
            notes=body.notes,
        ),
        source=AGENT,
        category_source=AGENT,
        commit=False,
    )
    entry = await audit.record_for_actor(
        db,
        actor,
        "transaction.create",
        entity_type="transaction",
        entity_id=created.id,
        after=audit.jsonable_dict(
            {
                "account_id": account.id,
                "date": body.date,
                "merchant": body.merchant,
                "amount": body.amount,
                "currency": currency,
                "category_id": body.category_id,
                "notes": body.notes,
            }
        ),
    )
    return TransactionWrite(
        transaction=await transaction_service.get_transaction(db, actor.user_id, created.id),
        changed=["created"],
        audit_id=entry.id,
    )


async def categorize(db: AsyncSession, actor: Actor, body: AgentCategorize) -> CategorizeResult:
    """Set one category on up to `MAX_BULK_IDS` rows, all or nothing: one unknown id, one deleted row or one
    category a person set (without `override_user`) refuses the whole call and changes nothing."""
    category = await get_owned(db, Category, actor.user_id, body.category_id) if body.category_id else None
    target_id = category.id if category is not None else None
    wanted = list(dict.fromkeys(body.transaction_ids))
    rows = await get_owned_many(db, Transaction, actor.user_id, wanted)
    gone = [r.id for r in rows if r.status == "void"]
    if gone:
        raise Conflict(f"Deleted or expired transactions cannot be categorized: {_ids(gone)}")
    user_set = [
        r.id
        for r in rows
        if r.category_source == USER and r.category_id not in (None, target_id) and not body.override_user
    ]
    if user_set:
        raise Conflict(
            f"{len(user_set)} transaction(s) have a category set by the user ({_ids(user_set)}); "
            "pass override_user=true to change them, or leave them out"
        )
    audit_ids: list[int] = []
    steps: list[dict[str, object]] = []
    unchanged = 0
    for row in sorted(rows, key=lambda r: r.id):
        if target_id is None:
            if row.category_id is None:
                unchanged += 1
                continue
        elif row.category_id == target_id and row.category_source in (USER, AGENT):
            unchanged += 1
            continue
        before = audit.snapshot(row, ("category_id", "category_source"))
        undo_before = undo.state_of(undo.TRANSACTION, row, undo.CATEGORY_FIELDS)
        row.category_id = target_id
        row.category_source = AGENT if target_id else None
        row.category_confidence = None
        steps.append(
            undo.changed_entry(
                undo.TRANSACTION,
                row.id,
                undo_before,
                undo.state_of(undo.TRANSACTION, row, undo.CATEGORY_FIELDS),
            )
        )
        diff_before, diff_after = audit.changed(
            before, audit.snapshot(row, ("category_id", "category_source"))
        )
        entry = await audit.record_for_actor(
            db,
            actor,
            "transaction.categorize",
            entity_type="transaction",
            entity_id=row.id,
            before=diff_before,
            after=diff_after,
        )
        audit_ids.append(entry.id)
    rule_id, rule_entry = await _create_rule(db, actor, body.create_rule, rows, target_id or "")
    if rule_entry is not None:
        steps.append(rule_entry)
    await db.flush()
    return CategorizeResult(
        updated=len(audit_ids),
        unchanged=unchanged,
        category_id=target_id,
        category_name=category.name if category is not None else None,
        transaction_ids=[r.id for r in sorted(rows, key=lambda r: r.id)],
        rule_id=rule_id,
        audit_ids=audit_ids,
        undo_token=await undo.record(db, actor, "transaction.categorize", steps),
    )


async def delete_transactions(db: AsyncSession, actor: Actor, transaction_ids: Sequence[str]) -> DeleteResult:
    """Soft-delete up to `MAX_BULK_IDS` rows (void, hidden, restorable), all or nothing."""
    wanted = list(dict.fromkeys(transaction_ids))
    rows = await transaction_service.locked_rows(db, actor.user_id, wanted)
    already = [r.id for r in rows if r.status == "void"]
    if already:
        raise Conflict(f"These transactions are already deleted or expired: {_ids(already)}")
    before = {r.id: audit.snapshot(r, DELETE_FIELDS) for r in rows}
    await transaction_service.soft_delete_rows(db, actor.user_id, rows, commit=False)
    audit_ids: list[int] = []
    for row in sorted(rows, key=lambda r: r.id):
        diff_before, diff_after = audit.changed(before[row.id], audit.snapshot(row, DELETE_FIELDS))
        entry = await audit.record_for_actor(
            db,
            actor,
            "transaction.delete",
            entity_type="transaction",
            entity_id=row.id,
            before={**diff_before, "merchant": row.merchant, "amount": audit.jsonable(row.amount)},
            after={**diff_after, "void_reason": DELETED_BY_USER},
        )
        audit_ids.append(entry.id)
    return DeleteResult(deleted=len(rows), transaction_ids=sorted(r.id for r in rows), audit_ids=audit_ids)
