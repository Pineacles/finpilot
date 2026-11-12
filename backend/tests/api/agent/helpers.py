"""Small builders for the agent API tests (synthetic data only)."""

from __future__ import annotations

import datetime as dt
from decimal import Decimal

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account
from app.models.categorization import Category
from app.models.ledger import Transaction


async def account(
    db: AsyncSession, user_id: str, name: str = "Bank", kind: str = "bank", **fields
) -> Account:
    row = Account(user_id=user_id, name=name, kind=kind, currency=fields.pop("currency", "CHF"), **fields)
    db.add(row)
    await db.flush()
    return row


async def category(
    db: AsyncSession, user_id: str, name: str = "Groceries", type_: str = "expense"
) -> Category:
    row = Category(user_id=user_id, name=name, type=type_)
    db.add(row)
    await db.flush()
    return row


async def txn(
    db: AsyncSession,
    user_id: str,
    acct: Account,
    amount: str,
    *,
    merchant: str = "Shop",
    date: dt.date | None = None,
    **fields,
) -> Transaction:
    day = date or dt.date(2026, 3, 10)
    status = fields.pop("status", "booked")
    row = Transaction(
        user_id=user_id,
        account_id=acct.id,
        date=day,
        merchant=merchant,
        amount=Decimal(amount),
        currency=fields.pop("currency", acct.currency),
        status=status,
        **fields,
    )
    db.add(row)
    await db.flush()
    return row
