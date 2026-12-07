"""Revision 0005 gives existing users the "Lottery & Gambling" category and a Swisslos merchant."""

from __future__ import annotations

import importlib.util
from pathlib import Path

from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy import select
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.categorization import CategorizationRule, Category, Merchant
from app.services.defaults import CATEGORY_TREE, SWISS_MERCHANTS, seed_defaults
from tests.api.agent import helpers

REVISION = Path(__file__).resolve().parents[2] / "alembic" / "versions" / "0005_lottery_category.py"


def _migration():
    spec = importlib.util.spec_from_file_location("rev0005", REVISION)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def _run(db: AsyncSession, step: str) -> None:
    def go(connection: Connection) -> None:
        with Operations.context(MigrationContext.configure(connection)):
            getattr(_migration(), step)()

    await (await db.connection()).run_sync(go)


async def test_new_installs_get_the_category_under_entertainment_and_the_merchant(db, user) -> None:
    owner = await user()
    await seed_defaults(db, owner.id)
    cats = {
        c.name: c for c in (await db.execute(select(Category).where(Category.user_id == owner.id))).scalars()
    }
    assert "Lottery & Gambling" in CATEGORY_TREE["Entertainment"]["subs"]
    assert cats["Lottery & Gambling"].parent_id == cats["Entertainment"].id
    merchant = (
        await db.execute(select(Merchant).where(Merchant.user_id == owner.id, Merchant.name == "Swisslos"))
    ).scalar_one()
    assert merchant.default_category_id == cats["Lottery & Gambling"].id
    assert SWISS_MERCHANTS["Swisslos"][1] == "Lottery & Gambling"


async def test_the_migration_adds_it_for_existing_users_once_and_keeps_their_data(db, user) -> None:
    other = await user()
    parent = await helpers.category(db, other.id, "Entertainment")
    await _run(db, "upgrade")
    await _run(db, "upgrade")  # running it again changes nothing
    theirs = (
        await db.execute(
            select(Category).where(Category.user_id == other.id, Category.name == "Lottery & Gambling")
        )
    ).scalar_one()
    assert theirs.parent_id == parent.id and theirs.type == "expense" and theirs.color_index in range(6)
    (merchant,) = (
        (await db.execute(select(Merchant).where(Merchant.user_id == other.id, Merchant.name == "Swisslos")))
        .scalars()
        .all()
    )
    assert merchant.default_category_id == theirs.id
    rules = (
        (await db.execute(select(CategorizationRule).where(CategorizationRule.merchant_id == merchant.id)))
        .scalars()
        .all()
    )
    assert [(r.pattern, r.created_by) for r in rules] == [("swisslos", "system")]


async def test_two_existing_categories_and_an_own_merchant_are_left_alone(db, user) -> None:
    old = await user()
    ent = await helpers.category(db, old.id, "Entertainment")
    misc = await helpers.category(db, old.id, "Misc")
    a = Category(user_id=old.id, name="Lottery & Gambling", type="expense", parent_id=misc.id)
    b = Category(user_id=old.id, name="Lottery & Gambling", type="expense", parent_id=ent.id)
    db.add_all([a, b])
    await db.flush()
    mine = Merchant(user_id=old.id, name="Swisslos", default_category_id=a.id)
    db.add(mine)
    await db.flush()
    await _run(db, "upgrade")
    cats = (
        (
            await db.execute(
                select(Category.id).where(Category.user_id == old.id, Category.name == "Lottery & Gambling")
            )
        )
        .scalars()
        .all()
    )
    assert sorted(cats) == sorted([a.id, b.id])
    ms = (
        (await db.execute(select(Merchant).where(Merchant.user_id == old.id, Merchant.name == "Swisslos")))
        .scalars()
        .all()
    )
    assert [m.id for m in ms] == [mine.id] and ms[0].default_category_id == a.id
    assert (
        await db.execute(select(CategorizationRule).where(CategorizationRule.merchant_id == mine.id))
    ).first() is None
    await _run(db, "downgrade")  # removes nothing of theirs
    assert (
        len(
            (
                await db.execute(
                    select(Category.id).where(
                        Category.user_id == old.id, Category.name == "Lottery & Gambling"
                    )
                )
            ).all()
        )
        == 2
    )
    assert (await db.execute(select(Merchant.id).where(Merchant.id == mine.id))).scalar_one() == mine.id


async def test_one_category_is_picked_per_user_preferring_an_expense_under_entertainment(db, user) -> None:
    owner = await user()
    ent = await helpers.category(db, owner.id, "Entertainment")
    misc = await helpers.category(db, owner.id, "Misc")
    wrong = Category(user_id=owner.id, name="Lottery & Gambling", type="income", parent_id=misc.id)
    right = Category(user_id=owner.id, name="Lottery & Gambling", type="expense", parent_id=ent.id)
    db.add_all([wrong, right])
    await db.flush()
    await _run(db, "upgrade")
    (merchant,) = (
        (await db.execute(select(Merchant).where(Merchant.user_id == owner.id, Merchant.name == "Swisslos")))
        .scalars()
        .all()
    )
    assert merchant.default_category_id == right.id


async def test_the_downgrade_removes_only_what_the_upgrade_inserted(db, user) -> None:
    owner = await user()
    await helpers.category(db, owner.id, "Entertainment")
    seeded = await user()
    await seed_defaults(
        db, seeded.id
    )  # the seed's own Swisslos merchant and category are not the migration's
    await _run(db, "upgrade")
    await _run(db, "downgrade")
    assert (
        await db.execute(
            select(Category).where(Category.user_id == owner.id, Category.name == "Lottery & Gambling")
        )
    ).first() is None
    assert (
        await db.execute(select(Merchant).where(Merchant.user_id == owner.id, Merchant.name == "Swisslos"))
    ).first() is None
    assert (
        await db.execute(
            select(Category).where(Category.user_id == seeded.id, Category.name == "Lottery & Gambling")
        )
    ).first() is not None
    assert (
        await db.execute(select(Merchant).where(Merchant.user_id == seeded.id, Merchant.name == "Swisslos"))
    ).first() is not None


async def test_the_downgrade_keeps_a_category_that_lines_use(db, user) -> None:
    owner = await user()
    await helpers.category(db, owner.id, "Entertainment")
    bank = await helpers.account(db, owner.id)
    await _run(db, "upgrade")
    cat = (
        await db.execute(
            select(Category).where(Category.user_id == owner.id, Category.name == "Lottery & Gambling")
        )
    ).scalar_one()
    await helpers.txn(db, owner.id, bank, "-100", category_id=cat.id, category_source="user")
    await _run(db, "downgrade")
    assert (await db.execute(select(Category.id).where(Category.id == cat.id))).scalar_one() == cat.id
