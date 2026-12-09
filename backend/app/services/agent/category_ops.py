"""Agent write that creates a category, with its audit row and undo entry.

Like the other agent writes nothing commits here. The category itself is made by the same service the
dashboard uses (`transaction_service.add_category`), so colour and defaults match.
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Conflict, Unprocessable
from app.models.categorization import Category
from app.schemas.agent import AgentCategoryCreate, CategoryWrite
from app.schemas.finance import CategoryCreate, CategoryResponse
from app.services import audit, transaction_service
from app.services.actor import Actor
from app.services.agent import undo
from app.services.ownership import get_owned


async def create(db: AsyncSession, actor: Actor, body: AgentCategoryCreate) -> CategoryWrite:
    existing = (
        await db.execute(
            select(Category)
            .where(Category.user_id == actor.user_id, func.lower(Category.name) == body.name.lower())
            .order_by(Category.id)
            .limit(1)
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise Conflict(
            f"A category named '{existing.name}' ({existing.type}) already exists (id {existing.id}). Use it."
        )
    if body.parent_id is not None:
        parent = await get_owned(db, Category, actor.user_id, body.parent_id)
        if parent.type != body.type:
            raise Unprocessable(
                f"The parent is a {parent.type} category; a {body.type} category needs a parent of the same type"
            )
    category = await transaction_service.add_category(db, actor.user_id, CategoryCreate(**body.model_dump()))
    await audit.record_for_actor(
        db,
        actor,
        "category.create",
        entity_type="category",
        entity_id=category.id,
        after=undo.state_of(undo.CATEGORY, category),
    )
    step = undo.entry(undo.CATEGORY, category.id, None, undo.state_of(undo.CATEGORY, category))
    token = await undo.record(db, actor, "category.create", [step])
    return CategoryWrite(**CategoryResponse.model_validate(category).model_dump(), undo_token=token)
