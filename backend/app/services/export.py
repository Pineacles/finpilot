"""Data export for the signed-in user: transactions as CSV and the whole account as a ZIP of JSON files.

Both are generators of bytes, so a large ledger is never held in memory: rows are read in partitions
with a server side cursor and written out as they come. Every query is filtered by `user_id`, and the
tables are read with their model's own columns minus the ones listed in `_EXCLUDED`, so no secret,
password hash or session data can slip in through a new column of a table that is exported.
Formats are described in docs/export.md.
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import json
import zipfile
from collections.abc import AsyncIterator
from decimal import Decimal
from typing import IO, Any, cast

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import clock
from app.models.account import Account, BalanceObservation
from app.models.categorization import CategorizationRule, Category, Merchant
from app.models.ledger import CardStatement, Transaction, TransactionSplit
from app.models.planning import Budget, Milestone, RecurringExpense, SavingsGoal, SubscriptionState
from app.models.portfolio import StockPosition, StockTransaction
from app.models.qr_bills import QrBill
from app.models.settings import UserSetting
from app.models.trips import Trip
from app.services import settings as settings_service
from app.services.transaction_service import TransactionFilter, filter_conditions

SCHEMA_VERSION = 1
PARTITION = 1000

CSV_COLUMNS = (
    "id",
    "date",
    "booking_date",
    "account",
    "amount",
    "currency",
    "merchant",
    "description",
    "category",
    "kind",
    "status",
    "notes",
    "source",
)
# Text typed by a person or sent by a bank. A cell that starts with one of these is a formula to a
# spreadsheet program, so it is written with a leading apostrophe (OWASP "CSV injection").
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")
_TEXT_COLUMNS = frozenset({"account", "merchant", "description", "category", "notes"})

# Columns that never leave the server. None of the exported tables has such a column today; the set is
# the guard for the day one does.
_EXCLUDED = frozenset(
    {"password_hash", "token", "token_hash", "key_hash", "secret", "totp_secret", "session_token"}
)


def _safe_text(value: str | None) -> str:
    if not value:
        return ""
    return "'" + value if value.startswith(_FORMULA_START) else value


def _jsonable(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, dt.datetime | dt.date):
        return value.isoformat()
    return value


def _row_dict(obj: Any) -> dict[str, Any]:
    return {c.key: _jsonable(getattr(obj, c.key)) for c in obj.__table__.columns if c.key not in _EXCLUDED}


async def transactions_csv(
    db: AsyncSession, user_id: str, flt: TransactionFilter, *, bom: bool = False
) -> AsyncIterator[bytes]:
    """The filtered transactions as CSV, oldest first (date, then id). Same filter as the list."""
    query = (
        select(Transaction, Account.name, Category.name)
        .join(Account, (Transaction.account_id == Account.id) & (Account.user_id == Transaction.user_id))
        .outerjoin(Category, Transaction.category_id == Category.id)
        .where(*filter_conditions(user_id, flt))
        .order_by(Transaction.date, Transaction.id)
    )
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(CSV_COLUMNS)
    head = buffer.getvalue()
    buffer.seek(0)
    buffer.truncate()
    yield (("﻿" if bom else "") + head).encode("utf-8")
    result = await db.stream(query.execution_options(yield_per=PARTITION))
    async for partition in result.partitions(PARTITION):
        for txn, account_name, category_name in partition:
            writer.writerow(
                [
                    txn.id,
                    txn.date.isoformat(),
                    txn.booking_date.isoformat() if txn.booking_date else "",
                    _safe_text(account_name),
                    f"{txn.amount:f}",
                    txn.currency,
                    _safe_text(txn.merchant),
                    _safe_text(txn.description),
                    _safe_text(category_name),
                    txn.kind,
                    txn.status,
                    _safe_text(txn.notes),
                    txn.source,
                ]
            )
        yield buffer.getvalue().encode("utf-8")
        buffer.seek(0)
        buffer.truncate()


class _Sink:
    """What `zipfile` writes into: it collects bytes until the generator hands them on. It has no
    `tell` and no `seek`, which makes `zipfile` write data descriptors instead of going back."""

    def __init__(self) -> None:
        self._chunks: list[bytes] = []

    def write(self, data: bytes, /) -> int:
        self._chunks.append(bytes(data))
        return len(data)

    def flush(self) -> None:
        return None

    def take(self) -> bytes:
        data = b"".join(self._chunks)
        self._chunks.clear()
        return data


# File name in the ZIP, model, whether the model has a user_id column to filter on, ordering columns.
_TABLES: tuple[tuple[str, Any, tuple[Any, ...]], ...] = (
    ("accounts.json", Account, (Account.name, Account.id)),
    (
        "balance_observations.json",
        BalanceObservation,
        (BalanceObservation.observed_at, BalanceObservation.id),
    ),
    ("categories.json", Category, (Category.id,)),
    ("merchants.json", Merchant, (Merchant.name, Merchant.id)),
    ("rules.json", CategorizationRule, (CategorizationRule.priority, CategorizationRule.id)),
    ("transactions.json", Transaction, (Transaction.date, Transaction.id)),
    ("transaction_splits.json", TransactionSplit, (TransactionSplit.transaction_id, TransactionSplit.id)),
    ("card_statements.json", CardStatement, (CardStatement.bill_date, CardStatement.id)),
    ("budgets.json", Budget, (Budget.id,)),
    ("savings_goals.json", SavingsGoal, (SavingsGoal.id,)),
    ("milestones.json", Milestone, (Milestone.id,)),
    ("recurring_expenses.json", RecurringExpense, (RecurringExpense.id,)),
    ("subscription_states.json", SubscriptionState, (SubscriptionState.key,)),
    ("qr_bills.json", QrBill, (QrBill.created_at, QrBill.id)),
    ("trips.json", Trip, (Trip.start_date, Trip.id)),
    ("stock_positions.json", StockPosition, (StockPosition.symbol, StockPosition.id)),
    ("stock_transactions.json", StockTransaction, (StockTransaction.executed_at, StockTransaction.id)),
)


def _encode(rows: list[dict[str, Any]], first: bool) -> bytes:
    parts = [json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in rows]
    return ((",\n" if not first else "") + ",\n".join(parts)).encode("utf-8")


async def account_zip(
    db: AsyncSession, user_id: str, *, created_at: dt.datetime | None = None
) -> AsyncIterator[bytes]:
    """Everything the user owns, as one ZIP of JSON arrays plus `manifest.json` (written last, with the
    counts of what was actually written). No secrets: settings flagged secret are left out, and no
    password hash, session or agent key table is read at all."""
    now = created_at or clock.utcnow()
    stamp = (now.year, now.month, now.day, now.hour, now.minute, now.second)
    sink = _Sink()
    counts: dict[str, int] = {}
    with zipfile.ZipFile(cast("IO[bytes]", sink), "w", zipfile.ZIP_DEFLATED) as archive:

        def entry(name: str) -> zipfile.ZipInfo:
            info = zipfile.ZipInfo(name, date_time=stamp)
            info.compress_type = zipfile.ZIP_DEFLATED
            return info

        for name, model, order in _TABLES:
            counts[name] = 0
            query = select(model).where(model.user_id == user_id).order_by(*order)
            with archive.open(entry(name), "w", force_zip64=True) as out:
                out.write(b"[\n")
                result = await db.stream(query.execution_options(yield_per=PARTITION))
                async for partition in result.partitions(PARTITION):
                    rows = []
                    for (obj,) in partition:
                        row = _row_dict(obj)
                        if model is Transaction:
                            # A card bill's stand-in on the card, made by the app, not by a bank.
                            row["derived"] = obj.source == "derived"
                        rows.append(row)
                    out.write(_encode(rows, counts[name] == 0))
                    counts[name] += len(rows)
                    data = sink.take()
                    if data:
                        yield data
                out.write(b"\n]\n")
            data = sink.take()
            if data:
                yield data

        counts["settings.json"] = 0
        setting_rows = (
            await db.execute(
                select(UserSetting)
                .where(UserSetting.user_id == user_id, UserSetting.is_secret.is_(False))
                .order_by(UserSetting.key)
            )
        ).scalars()
        settings_out = [
            {"key": s.key, "value": s.value, "updated_at": _jsonable(s.updated_at)}
            for s in setting_rows
            if not settings_service.is_secret(s.key)
        ]
        counts["settings.json"] = len(settings_out)
        archive.writestr(
            entry("settings.json"), json.dumps(settings_out, ensure_ascii=False, indent=1) + "\n"
        )

        manifest = {
            "app": "finpilot",
            "schema_version": SCHEMA_VERSION,
            "created_at": now.isoformat(),
            "counts": counts,
            "notes": {
                "money": "Decimal strings with a dot, in the currency of the row.",
                "dates": "ISO 8601. Timestamps carry their UTC offset.",
                "derived": "Transactions with derived=true were created by the app as the card side of a bill payment, not read from a bank.",
                "left_out": "Password hash, sessions, agent keys, recovery codes and settings flagged secret.",
            },
        }
        archive.writestr(entry("manifest.json"), json.dumps(manifest, ensure_ascii=False, indent=1) + "\n")
    data = sink.take()
    if data:
        yield data
