"""Merchant auto-categorization rule CRUD for the dashboard router
(api/endpoints/merchants.py); the agent API manages rules through `services/rules.py`. These are user-owned "when a
transaction matches pattern X, categorize it as Y" rules, distinct from
`transaction_service.upsert_merchant_rule`, which is the auto-upsert path
categorization triggers; this module is the direct user-facing CRUD.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Invalid
from app.models.categorization import Category, Merchant
from app.schemas.merchants import MerchantCreate, MerchantResponse, MerchantUpdate
from app.schemas.rule_tools import MerchantPreview, PatternPreview, RuleDraft
from app.services import rule_gate, rule_preview
from app.services.merchant_patterns import load_patterns, set_patterns, split_patterns
from app.services.ownership import check_owned


class MerchantNotFoundError(Exception):
    def __init__(self, merchant_id: str):
        self.merchant_id = merchant_id
        super().__init__(f"Merchant not found: {merchant_id}")


async def list_merchants(db: AsyncSession, user_id: str) -> list[MerchantResponse]:
    result = await db.execute(
        select(Merchant, Category)
        .outerjoin(Category, Merchant.default_category_id == Category.id)
        .where(Merchant.user_id == user_id)
        .order_by(Merchant.name)
    )
    rows = result.all()
    patterns = await load_patterns(db, user_id, [m.id for m, _ in rows])
    merchants = []
    for m, cat in rows:
        r = _response(m, patterns.get(m.id, []))
        r.category_name = cat.name if cat else None
        merchants.append(r)
    return merchants


def _response(m: Merchant, patterns: list[str]) -> MerchantResponse:
    r = MerchantResponse.model_validate(m)
    r.patterns = "|".join(patterns)
    return r


def _strict(patterns: list[str]) -> list[str]:
    """Refuse a pattern that is only a payment channel ("twint", "kartenzahlung"): it would file
    the lines of every receiver under this merchant."""
    for pattern in patterns:
        if any(
            p.code == "channel_only" for p in rule_gate.pattern_problems("description", "contains", pattern)
        ):
            raise Invalid(
                f"The pattern '{pattern[:60]}' is a payment channel or generic bank wording, not a merchant: "
                "use the merchant's own name"
            )
    return patterns


async def create_merchant(db: AsyncSession, user_id: str, body: MerchantCreate) -> MerchantResponse:
    await check_owned(db, Category, user_id, body.default_category_id)
    patterns = _strict(split_patterns(body.patterns))
    m = Merchant(
        user_id=user_id,
        name=body.name,
        default_category_id=body.default_category_id,
        is_system=False,
    )
    db.add(m)
    await db.flush()
    await set_patterns(db, user_id, m.id, patterns)
    await db.commit()
    await db.refresh(m)
    return _response(m, patterns)


async def _get_owned(db: AsyncSession, user_id: str, merchant_id: str) -> Merchant:
    result = await db.execute(select(Merchant).where(Merchant.id == merchant_id, Merchant.user_id == user_id))
    m = result.scalar_one_or_none()
    if not m:
        raise MerchantNotFoundError(merchant_id)
    return m


async def update_merchant(
    db: AsyncSession, user_id: str, merchant_id: str, body: MerchantUpdate
) -> MerchantResponse:
    m = await _get_owned(db, user_id, merchant_id)
    changes = body.model_dump(exclude_unset=True)
    await check_owned(db, Category, user_id, changes.get("default_category_id"))
    patterns_text = changes.pop("patterns", None)
    for field, value in changes.items():
        setattr(m, field, value)
    if patterns_text is not None:
        await set_patterns(db, user_id, m.id, _strict(split_patterns(patterns_text)))
    await db.commit()
    await db.refresh(m)
    patterns = (await load_patterns(db, user_id, [m.id])).get(m.id, [])

    cat_name = None
    if m.default_category_id:
        cat_result = await db.execute(
            select(Category).where(Category.id == m.default_category_id, Category.user_id == user_id)
        )
        cat = cat_result.scalar_one_or_none()
        cat_name = cat.name if cat else None

    r = _response(m, patterns)
    r.category_name = cat_name
    return r


async def delete_merchant(db: AsyncSession, user_id: str, merchant_id: str) -> None:
    m = await _get_owned(db, user_id, merchant_id)
    await db.delete(m)
    await db.commit()


async def preview_patterns(
    db: AsyncSession, user_id: str, patterns_text: str, default_category_id: str | None
) -> MerchantPreview:
    """What each pattern of a merchant rule would catch among the old lines (read only). A pattern
    is looked for in the line's description, like the import does; how many different receivers it
    catches shows how broad it is."""
    await check_owned(db, Category, user_id, default_category_id)
    rows = await rule_preview.load_rows(db, user_id)
    items: list[PatternPreview] = []
    budget = rule_preview.Budget()
    for pattern in split_patterns(patterns_text)[:20]:
        draft = RuleDraft(match_field="description", match_type="contains", pattern=pattern)
        pv = await rule_preview.run_matching(
            user_id,
            rule_preview.build_preview,
            rows,
            draft,
            {},
            category_id=None,
            include_auto=True,
            sample=0,
            budget=budget,
        )
        found = rule_gate.pattern_problems("description", "contains", pattern)
        items.append(
            PatternPreview(
                pattern=pattern,
                allowed=all(p.code != "channel_only" for p in found),
                problems=[p.message for p in found],
                matched=pv.counts.matched,
                uncategorized=pv.counts.uncategorized,
                auto_categorized=pv.counts.auto_categorized,
                hand_set=pv.counts.hand_set,
                receiver_count=pv.counterparty_count,
                receivers=[c.name for c in pv.counterparties[:3]],
            )
        )
    return MerchantPreview(
        items=items,
        note="Saving a rule changes no old transaction. Hand-set categories are never changed.",
    )
