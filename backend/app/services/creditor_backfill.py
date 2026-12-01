"""Fill the structured creditor reference of bank rows imported before it was read.

`valiant_camt053` now keeps the creditor reference (QR reference) of every payment line in
`source_refs["creditor_ref"]`. Rows imported earlier lack it. The encrypted original of each camt file
is still stored with its import batch, so it is parsed again and each line is matched to its existing
row by `(account, external_ref)`, the reference the bank gave the entry, which is the same on every
parse. ONLY that one key is written: amounts, dates, texts, categories, kinds and links are never
touched, and a row that already has a reference keeps it. A dry run counts what would be filled.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors.base import ParseError, ParseOptions
from app.connectors.valiant_camt053 import parse_camt053
from app.core.crypto import decrypt_bytes
from app.ingest.apply import CREDITOR_REF
from app.models.account import Account
from app.models.ledger import ImportBatch, Transaction

CONNECTOR = "valiant_camt053"


@dataclass(slots=True)
class BackfillResult:
    batches: int = 0
    unreadable: int = 0  # raw copy purged, undecryptable or not parseable any more
    lines_with_reference: int = 0
    rows_filled: int = 0
    rows_already_set: int = 0
    lines_without_row: int = 0  # the row was deleted or never imported


async def backfill_creditor_refs(db: AsyncSession, user_id: str, *, apply: bool) -> BackfillResult:
    result = BackfillResult()
    batches = (
        (
            await db.execute(
                select(ImportBatch)
                .where(
                    ImportBatch.user_id == user_id,
                    ImportBatch.connector == CONNECTOR,
                    ImportBatch.status == "committed",
                    ImportBatch.raw_enc.is_not(None),
                    ImportBatch.account_id.is_not(None),
                )
                .order_by(ImportBatch.created_at, ImportBatch.id)
            )
        )
        .scalars()
        .all()
    )
    done_files: set[tuple[str, int]] = set()
    for batch in batches:
        result.batches += 1
        assert batch.raw_enc is not None
        assert batch.account_id is not None
        plain = decrypt_bytes(batch.raw_enc)
        account = await db.get(Account, batch.account_id)
        if plain is None or account is None:
            result.unreadable += 1
            continue
        try:
            statements = parse_camt053(plain, ParseOptions(currency=account.currency))
        except ParseError:
            result.unreadable += 1
            continue
        if batch.part_index >= len(statements) or (batch.file_sha256, batch.part_index) in done_files:
            continue
        done_files.add((batch.file_sha256, batch.part_index))
        for line in statements[batch.part_index].lines:
            if not line.creditor_ref:
                continue
            result.lines_with_reference += 1
            if not line.external_ref:
                result.lines_without_row += 1
                continue
            row = (
                await db.execute(
                    select(Transaction).where(
                        Transaction.user_id == user_id,
                        Transaction.account_id == batch.account_id,
                        Transaction.external_ref == line.external_ref,
                    )
                )
            ).scalar_one_or_none()
            if row is None:
                result.lines_without_row += 1
            elif (row.source_refs or {}).get(CREDITOR_REF):
                result.rows_already_set += 1
            else:
                result.rows_filled += 1
                if apply:
                    row.source_refs = {**(row.source_refs or {}), CREDITOR_REF: line.creditor_ref}
    if apply:
        await db.flush()
    return result
