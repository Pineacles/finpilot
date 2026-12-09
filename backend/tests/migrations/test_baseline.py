"""The squashed baseline migration: it must match the models and be reversible."""

from __future__ import annotations

from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncEngine

from alembic import command
from app.core.database import Base
from tests.conftest import alembic_config

EXPECTED_TABLE_COUNT = 38


def _diff(connection: Connection) -> list:
    context = MigrationContext.configure(connection, opts={"compare_type": True})
    return compare_metadata(context, Base.metadata)


def _table_names(connection: Connection) -> set[str]:
    return set(inspect(connection).get_table_names())


async def test_upgrade_head_matches_models(engine: AsyncEngine) -> None:
    async with engine.connect() as conn:
        assert await conn.run_sync(_diff) == []
        names = await conn.run_sync(_table_names)
    assert names == {*Base.metadata.tables, "alembic_version"}
    assert len(Base.metadata.tables) == EXPECTED_TABLE_COUNT


async def test_partial_and_null_aware_indexes_exist(engine: AsyncEngine) -> None:
    async with engine.connect() as conn:
        rows = await conn.execute(
            text("SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'public'")
        )
        defs = dict(rows.all())
    for name in (
        "uq_accounts_user_iban",
        "uq_accounts_user_card",
        "ix_txn_pending_match",
        "uq_txn_external_ref",
        "uq_txn_dedup_key",
        "ix_txn_review",
        "uq_card_statements_bank_txn",
        "uq_trades_external_ref",
    ):
        assert " WHERE " in defs[name], name
    for name in ("uq_categories_user_parent_name", "uq_snapshots"):
        assert "NULLS NOT DISTINCT" in defs[name], name
    assert "created_at DESC" in defs["ix_audit_log_user_created"]


async def test_downgrade_base_and_upgrade_again(engine: AsyncEngine) -> None:
    def downgrade(connection: Connection) -> None:
        command.downgrade(alembic_config(connection), "base")

    def upgrade(connection: Connection) -> None:
        command.upgrade(alembic_config(connection), "head")

    async with engine.begin() as conn:
        await conn.run_sync(downgrade)
        assert await conn.run_sync(_table_names) <= {"alembic_version"}
        await conn.run_sync(upgrade)
        assert await conn.run_sync(_diff) == []
        assert await conn.run_sync(_table_names) == {*Base.metadata.tables, "alembic_version"}


async def test_category_date_index_exists_and_revision_0007_reverses(engine: AsyncEngine) -> None:
    async def index_def(conn) -> str | None:
        row = await conn.execute(
            text("SELECT indexdef FROM pg_indexes WHERE indexname = 'ix_txn_user_category_date'")
        )
        found = row.scalar_one_or_none()
        return None if found is None else str(found)

    async with engine.connect() as conn:
        definition = await index_def(conn)
    assert definition is not None
    assert "(user_id, category_id, date DESC, id DESC)" in definition

    def step(connection: Connection, direction: str) -> None:
        # Down to the revision before 0007, whatever later revisions sit on top of it.
        getattr(command, direction)(
            alembic_config(connection), "0006" if direction == "downgrade" else "head"
        )

    async with engine.begin() as conn:
        await conn.run_sync(step, "downgrade")
        assert await index_def(conn) is None
        await conn.run_sync(step, "upgrade")
        assert await index_def(conn) is not None
