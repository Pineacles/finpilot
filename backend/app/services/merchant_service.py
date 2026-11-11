"""Merchant auto-categorization rule CRUD, shared between the JWT dashboard
router (api/endpoints/merchants.py) and the API-key agent router
(api/endpoints/agent_finance_router.py). These are user-owned "when a
transaction matches pattern X, categorize it as Y" rules, distinct from
`transaction_service.upsert_merchant_rule`, which is the auto-upsert path
categorization triggers; this module is the direct user-facing CRUD.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.categorization import Category, Merchant
from app.schemas.merchants import MerchantCreate, MerchantResponse, MerchantUpdate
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


async def create_merchant(db: AsyncSession, user_id: str, body: MerchantCreate) -> MerchantResponse:
    await check_owned(db, Category, user_id, body.default_category_id)
    m = Merchant(
        user_id=user_id,
        name=body.name,
        default_category_id=body.default_category_id,
        is_system=False,
    )
    db.add(m)
    await db.flush()
    patterns = split_patterns(body.patterns)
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
        await set_patterns(db, user_id, m.id, split_patterns(patterns_text))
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
