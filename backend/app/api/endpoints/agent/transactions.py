"""Agent API: transactions (list, read, change, add a cash entry, categorize, delete)."""

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Query, status

from app.api.endpoints.agent._common import Db, Paging, Read, Write
from app.schemas.agent import (
    AgentCategorize,
    AgentIds,
    AgentTransactionCreate,
    AgentTransactionDetail,
    AgentTransactionUpdate,
    CategorizeResult,
    DeleteResult,
    LookupResult,
    Page,
    TransactionLookup,
    TransactionWrite,
    UndoRequest,
    UndoResult,
)
from app.schemas.finance import TransactionResponse
from app.services import transaction_service
from app.services.agent import provenance, undo
from app.services.agent import transactions as agent_transactions
from app.services.agent.idempotency import run_once
from app.services.transaction_service import TransactionFilter

router = APIRouter(tags=["agent-transactions"])


@router.get("/transactions", response_model=Page[TransactionResponse], summary="List transactions")
async def list_transactions(
    ctx: Read,
    db: Db,
    page: Paging,
    category_id: str | None = None,
    category: Annotated[str | None, Query(description="Category name")] = None,
    account_id: str | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
    search: Annotated[str | None, Query(description="Part of the merchant name")] = None,
    status: Literal["pending", "booked", "void"] | None = None,
    kind: Literal["regular", "transfer", "settlement", "adjustment"] | None = None,
    uncategorized: bool = False,
    needs_review: bool | None = None,
    estimated: Annotated[
        bool | None,
        Query(description="true: only rows whose amount is an estimate; false: only exact amounts"),
    ] = None,
    category_source: Annotated[
        Literal["rule", "merchant", "history", "classifier", "ai", "agent", "user", "card"] | None,
        Query(description="Who set the category"),
    ] = None,
    counted: Annotated[
        bool, Query(description="Only rows that count as income or spending (the monthly review's filter)")
    ] = False,
    direction: Literal["spending", "income"] | None = None,
    include_void: Annotated[bool, Query(description="Also deleted and expired rows")] = False,
) -> Page[TransactionResponse]:
    """Transactions newest first (date, then id: stable). Void rows (deleted, expired) are hidden
    unless `include_void` or `status=void`. The same filters give the same rows as the dashboard list
    (`GET /api/dashboard/transactions`)."""
    flt = TransactionFilter(
        category_id=category_id,
        category_name=category,
        account_id=account_id,
        from_date=from_date,
        to_date=to_date,
        search=search,
        status=status,
        kind=kind,
        uncategorized=uncategorized,
        needs_review=needs_review,
        estimated=estimated,
        category_source=category_source,
        counted=counted,
        direction=direction,
        include_void=include_void,
    )
    items = await transaction_service.list_transactions(
        db, ctx.user_id, flt=flt, limit=page.limit, offset=page.offset
    )
    total = await transaction_service.count_transactions(db, ctx.user_id, flt)
    return Page.of(items, total, page.limit, page.offset)


@router.post("/transactions/lookup", response_model=LookupResult, summary="Several transactions by id")
async def lookup_transactions(body: TransactionLookup, ctx: Read, db: Db) -> LookupResult:
    """The rows for up to 100 ids in one read (deleted ones included), for the state before a change.
    Ids that are unknown or belong to someone else come back in `missing`, never told apart. A read:
    it changes nothing, so a read key may call it."""
    return await provenance.lookup(db, ctx.user_id, body.transaction_ids)


@router.get(
    "/transactions/{transaction_id}", response_model=AgentTransactionDetail, summary="One transaction"
)
async def get_transaction(transaction_id: str, ctx: Read, db: Db) -> AgentTransactionDetail:
    """One transaction, including deleted ones, with its `provenance`: source and source references,
    the statement it was imported from (file name sanitized, period), the notifications linked to it
    (id, source, time, status; never their text), what each statement upgrade replaced and why, who set
    the category and notes, the card bill and transfer peer, and the original amount when estimated.
    404 for an unknown id or another user's."""
    return await provenance.get_detail(db, ctx.user_id, transaction_id)


@router.patch(
    "/transactions/{transaction_id}", response_model=TransactionWrite, summary="Change one transaction"
)
async def update_transaction(
    transaction_id: str, body: AgentTransactionUpdate, ctx: Write, db: Db
) -> dict[str, object]:
    """Set the category, notes or merchant of ONE transaction (never of "all with the same
    merchant"). A category or notes the user set stay unless `override_user` is true (409 otherwise).
    The category is stored as `category_source=agent`. `category_id: null` clears the category (same
    protection of the user's choice). `create_rule` also stores a rule from the correction. Audited;
    the answer carries an `undo_token` for `POST /undo`; honours `Idempotency-Key`."""
    return await run_once(
        db,
        ctx,
        ctx.fingerprint(body),
        lambda: agent_transactions.update_transaction(db, ctx.actor, transaction_id, body),
    )


@router.post(
    "/transactions",
    response_model=TransactionWrite,
    status_code=status.HTTP_201_CREATED,
    summary="Add a manual cash entry",
)
async def create_transaction(body: AgentTransactionCreate, ctx: Write, db: Db) -> dict[str, object]:
    """Add a transaction to a CASH account (negative amount = money out). Other accounts are filled
    from statements and notifications and are refused (400). Audited; honours `Idempotency-Key`."""
    return await run_once(
        db, ctx, ctx.fingerprint(body), lambda: agent_transactions.create_transaction(db, ctx.actor, body)
    )


@router.post("/transactions/categorize", response_model=CategorizeResult, summary="Categorize many")
async def categorize_transactions(body: AgentCategorize, ctx: Write, db: Db) -> dict[str, object]:
    """Set one category on up to 100 transactions, ALL OR NOTHING: an unknown id, a deleted row, or a
    category the user set (without `override_user`) refuses the whole call. Stored as
    `category_source=agent`; `category_id: null` clears the category instead. `create_rule` also stores a
    rule (`true` derives it from the shared raw merchant text). Audited per transaction; the answer
    carries an `undo_token` for `POST /undo`; honours `Idempotency-Key`."""
    return await run_once(
        db, ctx, ctx.fingerprint(body), lambda: agent_transactions.categorize(db, ctx.actor, body)
    )


@router.post("/transactions/bulk-delete", response_model=DeleteResult, summary="Delete many (soft)")
async def bulk_delete_transactions(body: AgentIds, ctx: Write, db: Db) -> dict[str, object]:
    """Soft-delete up to 100 transactions, all or nothing. They are hidden from lists and stats and
    can be restored with `POST /review/{id}/resolve` (kind `deleted_transaction`, action `restore`)."""
    return await run_once(
        db,
        ctx,
        ctx.fingerprint(body),
        lambda: agent_transactions.delete_transactions(db, ctx.actor, body.transaction_ids),
    )


@router.delete("/transactions/{transaction_id}", response_model=DeleteResult, summary="Delete one (soft)")
async def delete_transaction(transaction_id: str, ctx: Write, db: Db) -> dict[str, object]:
    """Soft-delete one transaction (restorable, see `bulk-delete`)."""
    return await run_once(
        db,
        ctx,
        ctx.fingerprint({"id": transaction_id}),
        lambda: agent_transactions.delete_transactions(db, ctx.actor, [transaction_id]),
    )


@router.post("/undo", response_model=UndoResult, summary="Take back an earlier change")
async def undo_change(body: UndoRequest, ctx: Write, db: Db) -> dict[str, object]:
    """Undo a categorize, a transaction edit or a rule write by the `undo_token` it returned: puts the
    exact earlier category and its source (also "no category"), notes, merchant or rule fields back.
    A row changed since (by the user or anyone) is refused and reported in `rows` (`changed_since`),
    the others are restored. A token works once, for 24 hours, for its own user (404 otherwise, 409
    when used or expired). Audited; honours `Idempotency-Key`."""
    return await run_once(db, ctx, ctx.fingerprint(body), lambda: undo.undo(db, ctx.actor, body.token))
