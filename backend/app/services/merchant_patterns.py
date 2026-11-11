"""Merchant match patterns, stored as `categorization_rules` rows.

A merchant's patterns used to be a pipe-separated text column. They are now one
rule per pattern (`merchant_id` set, `contains` on `merchant_raw`). This module
keeps the old "list of patterns per merchant" view for the code that has not
moved to the rule engine yet.
"""

from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.categorization import CategorizationRule

PATTERN_FIELD = "merchant_raw"
PATTERN_TYPE = "contains"
PATTERN_MAX_LEN = 255


def split_patterns(text: str | None) -> list[str]:
    """Split the legacy pipe-separated form into clean, de-duplicated patterns."""
    seen: dict[str, None] = {}
    for raw in (text or "").split("|"):
        pattern = raw.strip()[:PATTERN_MAX_LEN]
        if pattern:
            seen.setdefault(pattern, None)
    return list(seen)


async def load_patterns(db: AsyncSession, user_id: str, merchant_ids: list[str]) -> dict[str, list[str]]:
    """Patterns per merchant id, in insertion order."""
    if not merchant_ids:
        return {}
    result = await db.execute(
        select(CategorizationRule.merchant_id, CategorizationRule.pattern)
        .where(
            CategorizationRule.user_id == user_id,
            CategorizationRule.merchant_id.in_(merchant_ids),
            CategorizationRule.match_field == PATTERN_FIELD,
            CategorizationRule.match_type == PATTERN_TYPE,
        )
        .order_by(CategorizationRule.created_at, CategorizationRule.id)
    )
    out: dict[str, list[str]] = {}
    for merchant_id, pattern in result.all():
        out.setdefault(merchant_id, []).append(pattern)
    return out


async def set_patterns(
    db: AsyncSession,
    user_id: str,
    merchant_id: str,
    patterns: list[str],
    *,
    created_by: str = "user",
    replace: bool = True,
) -> None:
    """Make `patterns` the merchant's patterns (`replace`) or add the missing ones."""
    current = (await load_patterns(db, user_id, [merchant_id])).get(merchant_id, [])
    if replace:
        await db.execute(
            delete(CategorizationRule).where(
                CategorizationRule.user_id == user_id,
                CategorizationRule.merchant_id == merchant_id,
                CategorizationRule.match_field == PATTERN_FIELD,
                CategorizationRule.match_type == PATTERN_TYPE,
            )
        )
        current = []
    for pattern in patterns:
        if pattern in current:
            continue
        db.add(
            CategorizationRule(
                user_id=user_id,
                merchant_id=merchant_id,
                match_field=PATTERN_FIELD,
                match_type=PATTERN_TYPE,
                pattern=pattern,
                created_by=created_by,
            )
        )
        current.append(pattern)
