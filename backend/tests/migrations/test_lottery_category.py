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
    old = await user()
    entertainment = await helpers.category(db, old.id, "Entertainment")
    mine = await helpers.category(db, old.id, "Lottery & Gambling")  # the user already made their own
    other = await user()
    parent = await helpers.category(db, other.id, "Entertainment")
    await db.flush()
    await _run(db, "upgrade")
    await _run(db, "upgrade")  # running it again changes nothing
    mine_after = (
        (
            await db.execute(
                select(Category).where(Category.user_id == old.id, Category.name == "Lottery & Gambling")
            )
        )
        .scalars()
        .all()
    )
    assert [c.id for c in mine_after] == [mine.id] and entertainment.id
    theirs = (
        await db.execute(
            select(Category).where(Category.user_id == other.id, Category.name == "Lottery & Gambling")
        )
    ).scalar_one()
    assert theirs.parent_id == parent.id and theirs.type == "expense" and theirs.color_index in range(6)
    merchants = (
        (
            await db.execute(
                select(Merchant).where(Merchant.name == "Swisslos", Merchant.user_id.in_([old.id, other.id]))
            )
        )
        .scalars()
        .all()
    )
    assert len(merchants) == 2
    rules = (
        (await db.execute(select(CategorizationRule).where(CategorizationRule.pattern == "swisslos")))
        .scalars()
        .all()
    )
    assert len(rules) == 2 and {r.created_by for r in rules} == {"system"}


async def test_the_downgrade_keeps_a_category_that_lines_use(db, user) -> None:
    from app.models.ledger import Transaction  # noqa: F401  (imported for the table)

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
