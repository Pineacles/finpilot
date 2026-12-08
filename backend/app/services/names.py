"""The names check: one row per shop, so the owner can fix a merchant name once for all its lines.

A row is every non-trip, non-void regular transaction whose bank text normalises to the same key
(`categorization.normalize_description`, digits and punctuation dropped). Nothing here guesses a new
name; it shows what the categoriser decided and how sure it was, and applies the owner's choice to
every line of the row. A category the owner set by hand on a single line is never overwritten unless
the call says so (`overwrite_user_set`).
"""

from __future__ import annotations

import datetime as dt
import re
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Invalid
from app.core.money import ZERO, to_decimal
from app.models.categorization import Category, Merchant
from app.models.enums import CategorySource, TransactionKind, TransactionStatus
from app.models.ledger import Transaction
from app.models.trips import NameCheck
from app.services.categorization import exact_pattern_match, normalize_description
from app.services.merchant_patterns import load_patterns, set_patterns

EXAMPLES = 3
_WORD = re.compile(r"[^\W\d_]+")
LOOSE_SOURCES = {CategorySource.HISTORY.value, CategorySource.CLASSIFIER.value}


def raw_text(t: Transaction) -> str:
    """What the bank sent for the line, one line: the merchant text, else the first description line."""
    first = (t.description or "").strip().split("\n")[0]
    return (t.merchant_raw or "").strip() or first or t.merchant


def name_key(text: str) -> str:
    """The shop a bank text belongs to: lower-case words only, no numbers, cities kept."""
    normalized = str(normalize_description(text)["normalized"] or text).lower()
    return " ".join(_WORD.findall(normalized))[:200] or "(no text)"


def search_text(t: Transaction) -> str:
    """The text the categoriser matched against for this line."""
    normalized = str(normalize_description(raw_text(t))["normalized"] or "")
    return f"{normalized} {(t.counterparty_name or '').lower()}"


def pattern_for(texts: list[str]) -> str:
    """The shortest stem of the row's key that appears in all its sample texts (three words, then two,
    then one), as a lower-case substring pattern for a merchant."""
    words = _WORD.findall(name_key(texts[0])) if texts else []
    for n in (3, 2, 1):
        candidate = " ".join(words[:n])
        if candidate and all(candidate in t.lower() for t in texts):
            return candidate
    return words[0] if words else ""


@dataclass
class _Row:
    key: str
    txns: list[Transaction] = field(default_factory=list)


async def _rows(db: AsyncSession, user_id: str) -> dict[str, _Row]:
    found = (
        (
            await db.execute(
                select(Transaction)
                .where(
                    Transaction.user_id == user_id,
                    Transaction.kind == TransactionKind.REGULAR.value,
                    Transaction.status != TransactionStatus.VOID.value,
                    Transaction.trip_id.is_(None),
                )
                .order_by(Transaction.date)
            )
        )
        .scalars()
        .all()
    )
    rows: dict[str, _Row] = {}
    for t in found:
        key = name_key(raw_text(t))
        rows.setdefault(key, _Row(key)).txns.append(t)
    return rows


def _top(values: list[Any]) -> Any:
    counted = Counter(v for v in values if v is not None)
    return counted.most_common(1)[0][0] if counted else None


def _how(row: _Row, exact: bool) -> str:
    source = _top([t.category_source for t in row.txns])
    if source is None:
        return "none"
    if source == CategorySource.USER.value:
        return "you"
    if source == CategorySource.RULE.value:
        return "rule"
    if source in (CategorySource.AI.value, CategorySource.AGENT.value):
        return "ai"
    if source == CategorySource.CARD.value:
        return "exact"
    if source == CategorySource.MERCHANT.value:
        return "exact" if exact else "loose"
    return "loose"  # history, classifier


async def list_names(
    db: AsyncSession,
    user_id: str,
    *,
    show: str = "unchecked",
    category_id: str | None = None,
    search: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    rows = await _rows(db, user_id)
    checked = set((await db.execute(select(NameCheck.key).where(NameCheck.user_id == user_id))).scalars())
    merchants = list((await db.execute(select(Merchant).where(Merchant.user_id == user_id))).scalars())
    patterns = await load_patterns(db, user_id, [m.id for m in merchants])
    cats = {
        c.id: c for c in (await db.execute(select(Category).where(Category.user_id == user_id))).scalars()
    }

    out = []
    for r in rows.values():
        money = sum((abs(to_decimal(t.amount)) for t in r.txns), ZERO)
        texts: list[str] = []
        for t in r.txns:
            text = raw_text(t)
            if text not in texts:
                texts.append(text)
        exact = exact_pattern_match(merchants, patterns, search_text(r.txns[0])) is not None
        how = _how(r, exact)
        cat_id = _top([t.category_id for t in r.txns])
        cat = cats.get(cat_id) if cat_id else None
        out.append(
            {
                "key": r.key,
                "examples": texts[:EXAMPLES],
                "more_examples": max(len(texts) - EXAMPLES, 0),
                "merchant": _top([t.merchant for t in r.txns]) or "",
                "category_id": cat_id,
                "category_name": cat.name if cat else None,
                "how": how,
                "loose": how == "loose",
                "set_by_you": sum(1 for t in r.txns if t.category_source == CategorySource.USER.value),
                "count": len(r.txns),
                "total": sum((to_decimal(t.amount) for t in r.txns), ZERO),
                "money": money,
                "first_date": r.txns[0].date,
                "last_date": r.txns[-1].date,
                "checked": r.key in checked,
                "_texts": [raw_text(t).lower() + " " + (t.counterparty_name or "").lower() for t in r.txns],
            }
        )

    total_money = sum((x["money"] for x in out), ZERO) or Decimal(1)
    checked_money = sum((x["money"] for x in out if x["checked"]), ZERO)
    progress = {
        "rows": len(out),
        "checked": sum(1 for x in out if x["checked"]),
        "loose": sum(1 for x in out if x["loose"] and not x["checked"]),
        "money_share_checked": (checked_money / total_money).quantize(Decimal("0.0001")),
    }

    def keep(x: dict[str, Any]) -> bool:
        if show == "unchecked" and x["checked"]:
            return False
        if show == "loose" and not x["loose"]:
            return False
        if show == "uncategorised" and x["category_id"] is not None:
            return False
        if category_id and x["category_id"] != category_id:
            return False
        if search:
            q = search.strip().lower()
            if q not in x["key"] and q not in x["merchant"].lower() and not any(q in t for t in x["_texts"]):
                return False
        return True

    shown = [x for x in out if keep(x)]
    shown.sort(key=lambda x: (x["checked"], not x["loose"], -(x["money"] * x["count"])))
    for x in out:
        x.pop("_texts")
    return {"progress": progress, "total": len(shown), "rows": shown[offset : offset + limit]}


async def row_transactions(db: AsyncSession, user_id: str, key: str) -> list[dict[str, Any]]:
    rows = await _rows(db, user_id)
    row = rows.get(key)
    return [
        {
            "id": t.id,
            "date": t.date,
            "raw": raw_text(t),
            "merchant": t.merchant,
            "amount": to_decimal(t.amount),
            "currency": t.currency,
            "category_source": t.category_source,
        }
        for t in (row.txns if row else [])
    ]


async def _select(
    db: AsyncSession, user_id: str, key: str | None, ids: list[str] | None
) -> list[Transaction]:
    if ids:
        found = (
            (
                await db.execute(
                    select(Transaction).where(Transaction.user_id == user_id, Transaction.id.in_(ids))
                )
            )
            .scalars()
            .all()
        )
        return list(found)
    if key:
        return list((await _rows(db, user_id)).get(key, _Row(key)).txns)
    raise Invalid("Give a name row or transaction ids")


async def _merchant(db: AsyncSession, user_id: str, name: str, category_id: str | None) -> Merchant:
    name = name.strip()
    if not name:
        raise Invalid("A merchant needs a name")
    found = (
        await db.execute(
            select(Merchant).where(
                Merchant.user_id == user_id,
                Merchant.name.ilike(name.replace("%", r"\%").replace("_", r"\_"), escape="\\"),
            )
        )
    ).scalar_one_or_none()
    if found:
        return found
    m = Merchant(user_id=user_id, name=name, default_category_id=category_id, is_system=False)
    db.add(m)
    await db.flush()
    return m


def _apply_category(txns: list[Transaction], category_id: str | None, overwrite: bool) -> tuple[int, int]:
    changed = skipped = 0
    for t in txns:
        if category_id is None or t.category_id == category_id:
            continue
        if t.category_source == CategorySource.USER.value and not overwrite:
            skipped += 1
            continue
        t.category_id = category_id
        t.category_source = CategorySource.USER.value
        changed += 1
    return changed, skipped


async def rename(
    db: AsyncSession,
    user_id: str,
    *,
    key: str | None,
    transaction_ids: list[str] | None,
    merchant_name: str,
    overwrite_user_set: bool = False,
) -> dict[str, Any]:
    """Name all lines of the row (or the chosen lines) after a merchant, picking it by name or creating
    it, and teach it the row's bank text so future imports match. The merchant's default category
    is applied to lines not set by hand."""
    txns = await _select(db, user_id, key, transaction_ids)
    if not txns:
        raise Invalid("Nothing to rename")
    current = _top([t.category_id for t in txns])
    m = await _merchant(db, user_id, merchant_name, current)
    pattern = pattern_for([search_text(t) for t in txns[:50]])
    if pattern:
        await set_patterns(db, user_id, m.id, [pattern], created_by="user", replace=False)
    for t in txns:
        t.merchant, t.merchant_id = m.name, m.id
    changed, skipped = _apply_category(txns, m.default_category_id, overwrite_user_set)
    await db.commit()
    return {
        "updated": len(txns),
        "category_changed": changed,
        "skipped_user_set": skipped,
        "merchant_id": m.id,
        "pattern": pattern,
    }


async def set_category(
    db: AsyncSession,
    user_id: str,
    *,
    key: str | None,
    transaction_ids: list[str] | None,
    category_id: str,
    overwrite_user_set: bool = False,
) -> dict[str, Any]:
    cat = (
        await db.execute(select(Category.id).where(Category.id == category_id, Category.user_id == user_id))
    ).scalar_one_or_none()
    if cat is None:
        raise Invalid("Unknown category")
    txns = await _select(db, user_id, key, transaction_ids)
    changed, skipped = _apply_category(txns, category_id, overwrite_user_set)
    merchant_ids = {t.merchant_id for t in txns}
    if len(merchant_ids) == 1 and None not in merchant_ids:  # one merchant: future lines follow
        m = (
            await db.execute(
                select(Merchant).where(Merchant.id == next(iter(merchant_ids)), Merchant.user_id == user_id)
            )
        ).scalar_one_or_none()
        if m:
            m.default_category_id = category_id
    await db.commit()
    return {"updated": len(txns), "category_changed": changed, "skipped_user_set": skipped}


async def merge(
    db: AsyncSession, user_id: str, *, from_key: str, into_key: str, overwrite_user_set: bool = False
) -> dict[str, Any]:
    """Make the lines of `from_key` the same merchant and category as `into_key`."""
    if from_key == into_key:
        raise Invalid("Pick a different row to merge into")
    rows = await _rows(db, user_id)
    if from_key not in rows or into_key not in rows:
        raise Invalid("Unknown name row")
    target = rows[into_key].txns
    name = _top([t.merchant for t in target]) or ""
    result = await rename(
        db,
        user_id,
        key=from_key,
        transaction_ids=None,
        merchant_name=name,
        overwrite_user_set=overwrite_user_set,
    )
    cat = _top([t.category_id for t in target])
    if cat:
        extra = await set_category(
            db,
            user_id,
            key=None,
            transaction_ids=[t.id for t in rows[from_key].txns],
            category_id=cat,
            overwrite_user_set=overwrite_user_set,
        )
        result["category_changed"] = max(result["category_changed"], extra["category_changed"])
        result["skipped_user_set"] = extra["skipped_user_set"]
    return result


async def mark_checked(db: AsyncSession, user_id: str, keys: list[str], checked: bool) -> int:
    if checked:
        have = set(
            (
                await db.execute(
                    select(NameCheck.key).where(NameCheck.user_id == user_id, NameCheck.key.in_(keys))
                )
            ).scalars()
        )
        for k in dict.fromkeys(keys):
            if k not in have:
                db.add(NameCheck(user_id=user_id, key=k[:255], checked_at=dt.datetime.now(dt.UTC)))
    else:
        await db.execute(delete(NameCheck).where(NameCheck.user_id == user_id, NameCheck.key.in_(keys)))
    await db.commit()
    return len(keys)
