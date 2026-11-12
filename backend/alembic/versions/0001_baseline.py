"""Squashed baseline: the complete schema of the revival plan, section A.

Fresh databases only. There is no data migration from the earlier chain.

Revision ID: 0001
Revises:
"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "quotes",
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("price", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column("currency", sa.CHAR(length=3), nullable=False),
        sa.Column("change", sa.Numeric(precision=18, scale=6), nullable=True),
        sa.Column("change_pct", sa.Numeric(precision=9, scale=4), nullable=True),
        sa.Column("as_of", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("symbol", name=op.f("pk_quotes")),
    )
    op.create_table(
        "daily_closes",
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("close_date", sa.Date(), nullable=False),
        sa.Column("close", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column("currency", sa.CHAR(length=3), nullable=False),
        sa.Column("source", sa.String(length=8), nullable=False),
        sa.CheckConstraint("source IN ('quote', 'feed', 'demo')", name=op.f("ck_daily_closes_source")),
        sa.PrimaryKeyConstraint("symbol", "close_date", name=op.f("pk_daily_closes")),
    )
    op.create_table(
        "users",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("display_name", sa.String(length=100), nullable=False),
        sa.Column("base_currency", sa.CHAR(length=3), nullable=False),
        sa.Column("timezone", sa.String(length=64), nullable=False),
        sa.Column("token_version", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("totp_secret_enc", sa.Text(), nullable=True),
        sa.Column("totp_enabled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("totp_last_step", sa.BigInteger(), nullable=True),
        sa.Column("failed_login_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("failed_window_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("public_share_token", sa.String(length=64), nullable=True),
        sa.Column("public_portfolio", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("email = lower(email)", name=op.f("ck_users_email_lowercase")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
    )
    op.create_index("uq_users_email", "users", ["email"], unique=True)
    op.create_index("uq_users_public_share_token", "users", ["public_share_token"], unique=True)
    op.create_table(
        "accounts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("kind", sa.String(length=8), nullable=False),
        sa.Column("currency", sa.CHAR(length=3), nullable=False),
        sa.Column("institution", sa.String(length=32), nullable=True),
        sa.Column("iban", sa.String(length=34), nullable=True),
        sa.Column("card_last4", sa.CHAR(length=4), nullable=True),
        sa.Column("external_label", sa.String(length=64), nullable=True),
        sa.Column("settlement_account_id", sa.Uuid(), nullable=True),
        sa.Column("settlement_match", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("opening_balance", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("opening_balance_date", sa.Date(), nullable=True),
        sa.Column("opening_balance_source", sa.String(length=8), nullable=True),
        sa.Column("reconciled_through", sa.Date(), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("kind IN ('bank', 'card', 'broker', 'cash')", name=op.f("ck_accounts_kind")),
        sa.CheckConstraint(
            "opening_balance_source IS NULL OR opening_balance_source IN ('manual', 'derived')",
            name=op.f("ck_accounts_opening_balance_source"),
        ),
        sa.CheckConstraint(
            "settlement_account_id IS NULL OR kind = 'card'", name=op.f("ck_accounts_settlement_card_only")
        ),
        sa.ForeignKeyConstraint(
            ["settlement_account_id", "user_id"],
            ["accounts.id", "accounts.user_id"],
            name=op.f("fk_accounts_settlement_account_id_user_id_accounts"),
            ondelete="SET NULL (settlement_account_id)",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_accounts_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounts")),
        sa.UniqueConstraint("id", "user_id", name="uq_accounts_id_user_id"),
    )
    op.create_index("ix_accounts_settlement_account_id", "accounts", ["settlement_account_id"], unique=False)
    op.create_index("ix_accounts_user_id", "accounts", ["user_id"], unique=False)
    op.create_index(
        "uq_accounts_user_card",
        "accounts",
        ["user_id", "card_last4"],
        unique=True,
        postgresql_where=sa.text("card_last4 IS NOT NULL"),
    )
    op.create_index(
        "uq_accounts_user_iban",
        "accounts",
        ["user_id", "iban"],
        unique=True,
        postgresql_where=sa.text("iban IS NOT NULL"),
    )
    op.create_index("uq_accounts_user_name", "accounts", ["user_id", "name"], unique=True)
    op.create_table(
        "agent_keys",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("prefix", sa.String(length=16), nullable=False),
        sa.Column("key_hash", sa.CHAR(length=64), nullable=False),
        sa.Column("scope", sa.String(length=8), nullable=False),
        sa.Column("ingest_source", sa.String(length=32), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_ip", sa.String(length=45), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "(scope = 'ingest') = (ingest_source IS NOT NULL)", name=op.f("ck_agent_keys_ingest_source")
        ),
        sa.CheckConstraint("scope IN ('read', 'write', 'ingest')", name=op.f("ck_agent_keys_scope")),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_agent_keys_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_keys")),
    )
    op.create_index("ix_agent_keys_user_id", "agent_keys", ["user_id"], unique=False)
    op.create_index("uq_agent_keys_key_hash", "agent_keys", ["key_hash"], unique=True)
    op.create_table(
        "categories",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("type", sa.String(length=10), nullable=False),
        sa.Column("parent_id", sa.Uuid(), nullable=True),
        sa.Column("icon", sa.String(length=50), nullable=True),
        sa.Column("color", sa.CHAR(length=7), nullable=True),
        sa.Column("color_index", sa.SmallInteger(), nullable=True),
        sa.Column("is_system", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("sort_order", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.CheckConstraint("type IN ('income', 'expense', 'transfer')", name=op.f("ck_categories_type")),
        sa.CheckConstraint(
            "color_index IS NULL OR color_index BETWEEN 0 AND 5", name=op.f("ck_categories_color_index")
        ),
        sa.ForeignKeyConstraint(
            ["parent_id", "user_id"],
            ["categories.id", "categories.user_id"],
            name=op.f("fk_categories_parent_id_user_id_categories"),
            ondelete="SET NULL (parent_id)",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_categories_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_categories")),
        sa.UniqueConstraint("id", "user_id", name="uq_categories_id_user_id"),
    )
    op.create_index("ix_categories_parent_id", "categories", ["parent_id"], unique=False)
    op.create_index(
        "uq_categories_user_parent_name",
        "categories",
        ["user_id", "parent_id", "name"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.create_table(
        "holding_colors",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("color_index", sa.SmallInteger(), nullable=False),
        sa.CheckConstraint("color_index BETWEEN 0 AND 5", name=op.f("ck_holding_colors_color_index")),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_holding_colors_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("user_id", "symbol", name=op.f("pk_holding_colors")),
    )
    op.create_table(
        "job_runs",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("job", sa.String(length=64), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=8), nullable=False),
        sa.Column("items", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("error", sa.String(length=500), nullable=True),
        sa.CheckConstraint(
            "status IN ('running', 'ok', 'failed', 'skipped')", name=op.f("ck_job_runs_status")
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_job_runs_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_job_runs")),
    )
    op.create_index(
        "ix_job_runs_job_started", "job_runs", ["job", sa.literal_column("started_at DESC")], unique=False
    )
    op.create_index("ix_job_runs_user_id", "job_runs", ["user_id"], unique=False)
    op.create_table(
        "mail_cursors",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("mailbox", sa.String(length=128), nullable=False),
        sa.Column("uidvalidity", sa.BigInteger(), nullable=False),
        sa.Column("last_uid", sa.BigInteger(), nullable=False),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.String(length=500), nullable=True),
        sa.Column("failure_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("failing_since", sa.DateTime(timezone=True), nullable=True),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_mail_cursors_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_mail_cursors")),
    )
    op.create_index("uq_mail_cursors_user_mailbox", "mail_cursors", ["user_id", "mailbox"], unique=True)
    op.create_table(
        "milestones",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("description", sa.String(length=500), nullable=True),
        sa.Column("target_date", sa.Date(), nullable=True),
        sa.Column("target_net_worth", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("target_savings", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("achieved", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("achieved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_milestones_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_milestones")),
    )
    op.create_index("ix_milestones_user_id", "milestones", ["user_id"], unique=False)
    op.create_table(
        "recovery_codes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("code_hash", sa.CHAR(length=64), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_recovery_codes_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recovery_codes")),
    )
    op.create_index("uq_recovery_codes_user_hash", "recovery_codes", ["user_id", "code_hash"], unique=True)
    op.create_table(
        "sessions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.CHAR(length=64), nullable=False),
        sa.Column("state", sa.String(length=16), nullable=False),
        sa.Column("token_version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("idle_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("user_agent", sa.String(length=255), nullable=True),
        sa.Column("ip", sa.String(length=45), nullable=True),
        sa.CheckConstraint("state IN ('mfa_pending', 'active')", name=op.f("ck_sessions_state")),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_sessions_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sessions")),
    )
    op.create_index("ix_sessions_expires_at", "sessions", ["expires_at"], unique=False)
    op.create_index("ix_sessions_user_id", "sessions", ["user_id"], unique=False)
    op.create_index("uq_sessions_token_hash", "sessions", ["token_hash"], unique=True)
    op.create_table(
        "login_failures",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("ip_hash", sa.CHAR(length=64), nullable=False),
        sa.Column("failed_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("last_failed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_login_failures_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("user_id", "ip_hash", name=op.f("pk_login_failures")),
    )
    op.create_index("ix_login_failures_last_failed_at", "login_failures", ["last_failed_at"], unique=False)
    op.create_table(
        "symbol_classifications",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("asset_type", sa.String(length=20), nullable=False),
        sa.Column("source", sa.String(length=10), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_symbol_classifications_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_symbol_classifications")),
    )
    op.create_index(
        "uq_symbol_class_user_symbol", "symbol_classifications", ["user_id", "symbol"], unique=True
    )
    op.create_table(
        "user_settings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("key", sa.String(length=100), nullable=False),
        sa.Column("value", sa.Text(), server_default="", nullable=False),
        sa.Column("is_secret", sa.Boolean(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_user_settings_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_settings")),
    )
    op.create_index("uq_user_settings_user_key", "user_settings", ["user_id", "key"], unique=True)
    op.create_table(
        "watchlist_items",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("added_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_watchlist_items_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_watchlist_items")),
    )
    op.create_index("ix_watchlist_items_user_id", "watchlist_items", ["user_id"], unique=False)
    op.create_index("uq_watchlist_user_symbol", "watchlist_items", ["user_id", "symbol"], unique=True)
    op.create_table(
        "audit_log",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("actor_email", sa.String(length=320), nullable=True),
        sa.Column("actor_kind", sa.String(length=8), nullable=False),
        sa.Column("agent_key_id", sa.Uuid(), nullable=True),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("entity_type", sa.String(length=32), nullable=True),
        sa.Column("entity_id", sa.Uuid(), nullable=True),
        sa.Column("before", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("after", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("request_id", sa.String(length=36), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "actor_kind IN ('user', 'agent', 'ingest', 'cli', 'system')", name=op.f("ck_audit_log_actor_kind")
        ),
        sa.ForeignKeyConstraint(
            ["agent_key_id"],
            ["agent_keys.id"],
            name=op.f("fk_audit_log_agent_key_id_agent_keys"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_audit_log_user_id_users"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_log")),
    )
    op.create_index("ix_audit_log_entity", "audit_log", ["entity_type", "entity_id"], unique=False)
    op.create_index(
        "ix_audit_log_user_created",
        "audit_log",
        ["user_id", sa.literal_column("created_at DESC")],
        unique=False,
    )
    op.create_table(
        "agent_idempotency",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("agent_key_id", sa.Uuid(), nullable=False),
        sa.Column("key_hash", sa.CHAR(length=64), nullable=False),
        sa.Column("request_hash", sa.CHAR(length=64), nullable=False),
        sa.Column("response", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["agent_key_id"],
            ["agent_keys.id"],
            name=op.f("fk_agent_idempotency_agent_key_id_agent_keys"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_agent_idempotency_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_idempotency")),
    )
    op.create_index("ix_agent_idempotency_created", "agent_idempotency", ["created_at"], unique=False)
    op.create_index(
        "uq_agent_idempotency_key", "agent_idempotency", ["agent_key_id", "key_hash"], unique=True
    )
    op.create_table(
        "agent_undo",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("agent_key_id", sa.Uuid(), nullable=True),
        sa.Column("token_hash", sa.CHAR(length=64), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("entries", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["agent_key_id"],
            ["agent_keys.id"],
            name=op.f("fk_agent_undo_agent_key_id_agent_keys"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_agent_undo_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_undo")),
    )
    op.create_index("ix_agent_undo_expires", "agent_undo", ["expires_at"], unique=False)
    op.create_index("ix_agent_undo_user_created", "agent_undo", ["user_id", "created_at"], unique=False)
    op.create_index("uq_agent_undo_token", "agent_undo", ["token_hash"], unique=True)
    op.create_table(
        "budgets",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("category_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("currency", sa.CHAR(length=3), nullable=False),
        sa.Column("period", sa.String(length=8), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("period IN ('weekly', 'monthly', 'yearly')", name=op.f("ck_budgets_period")),
        sa.ForeignKeyConstraint(
            ["category_id", "user_id"],
            ["categories.id", "categories.user_id"],
            name=op.f("fk_budgets_category_id_user_id_categories"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_budgets_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_budgets")),
    )
    op.create_index("ix_budgets_user_id", "budgets", ["user_id"], unique=False)
    op.create_table(
        "import_batches",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=True),
        sa.Column("connector", sa.String(length=32), nullable=False),
        sa.Column("filename", sa.String(length=255), nullable=False),
        sa.Column("file_sha256", sa.CHAR(length=64), nullable=False),
        sa.Column("part_index", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("statement_id", sa.String(length=64), nullable=True),
        sa.Column("sequence_no", sa.Integer(), nullable=True),
        sa.Column("period_start", sa.Date(), nullable=True),
        sa.Column("period_end", sa.Date(), nullable=True),
        sa.Column("opening_balance", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("closing_balance", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("rows_total", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("rows_inserted", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("rows_merged", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("rows_duplicate", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("rows_failed", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("reconciliation", sa.String(length=16), server_default="not_applicable", nullable=False),
        sa.Column("reconciliation_diff", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("adjustment_amount", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("adjustment_reason", sa.String(length=255), nullable=True),
        sa.Column("adjusted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "report",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("raw_enc", sa.LargeBinary(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("committed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "reconciliation IN ('not_applicable', 'unverified', 'balanced', 'mismatch', 'gap')",
            name=op.f("ck_import_batches_reconciliation"),
        ),
        sa.CheckConstraint(
            "status IN ('received', 'committed', 'failed')", name=op.f("ck_import_batches_status")
        ),
        sa.ForeignKeyConstraint(
            ["account_id", "user_id"],
            ["accounts.id", "accounts.user_id"],
            name=op.f("fk_import_batches_account_id_user_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_import_batches_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_import_batches")),
        sa.UniqueConstraint("id", "user_id", name="uq_import_batches_id_user_id"),
    )
    op.create_index(
        "ix_import_batches_account_period",
        "import_batches",
        ["account_id", sa.literal_column("period_end DESC")],
        unique=False,
    )
    op.create_index(
        "uq_import_batches_file", "import_batches", ["user_id", "file_sha256", "part_index"], unique=True
    )
    op.create_table(
        "import_profiles",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=True),
        sa.Column("mapping", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id", "user_id"],
            ["accounts.id", "accounts.user_id"],
            name=op.f("fk_import_profiles_account_id_user_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_import_profiles_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_import_profiles")),
    )
    op.create_index("uq_import_profiles_user_name", "import_profiles", ["user_id", "name"], unique=True)
    op.create_table(
        "merchants",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("default_category_id", sa.Uuid(), nullable=True),
        sa.Column("is_system", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["default_category_id", "user_id"],
            ["categories.id", "categories.user_id"],
            name=op.f("fk_merchants_default_category_id_user_id_categories"),
            ondelete="SET NULL (default_category_id)",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_merchants_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_merchants")),
        sa.UniqueConstraint("id", "user_id", name="uq_merchants_id_user_id"),
    )
    op.create_index("uq_merchants_user_name", "merchants", ["user_id", "name"], unique=True)
    op.create_table(
        "portfolio_snapshots",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=True),
        sa.Column("snapshot_date", sa.Date(), nullable=False),
        sa.Column("total_value", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("total_cost", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("total_pnl", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("currency", sa.CHAR(length=3), nullable=False),
        sa.Column("written_by", sa.String(length=8), nullable=False),
        sa.CheckConstraint("written_by IN ('job', 'manual')", name=op.f("ck_portfolio_snapshots_written_by")),
        sa.ForeignKeyConstraint(
            ["account_id", "user_id"],
            ["accounts.id", "accounts.user_id"],
            name=op.f("fk_portfolio_snapshots_account_id_user_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_portfolio_snapshots_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_portfolio_snapshots")),
    )
    op.create_index(
        "uq_snapshots",
        "portfolio_snapshots",
        ["user_id", "account_id", "snapshot_date"],
        unique=True,
        postgresql_nulls_not_distinct=True,
    )
    op.create_table(
        "savings_goals",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("target_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column(
            "current_amount", sa.Numeric(precision=14, scale=2), server_default=sa.text("0"), nullable=False
        ),
        sa.Column("target_date", sa.Date(), nullable=True),
        sa.Column("currency", sa.CHAR(length=3), nullable=False),
        sa.Column("linked_account_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["linked_account_id", "user_id"],
            ["accounts.id", "accounts.user_id"],
            name=op.f("fk_savings_goals_linked_account_id_user_id_accounts"),
            ondelete="SET NULL (linked_account_id)",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_savings_goals_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_savings_goals")),
    )
    op.create_index("ix_savings_goals_user_id", "savings_goals", ["user_id"], unique=False)
    op.create_table(
        "stock_positions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("isin", sa.CHAR(length=12), nullable=True),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("asset_type", sa.String(length=12), nullable=True),
        sa.Column("quantity", sa.Numeric(precision=20, scale=8), nullable=False),
        sa.Column("avg_cost_price", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column("currency", sa.CHAR(length=3), nullable=False),
        sa.Column("source", sa.String(length=32), server_default="manual", nullable=False),
        sa.Column("external_ref", sa.String(length=128), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id", "user_id"],
            ["accounts.id", "accounts.user_id"],
            name=op.f("fk_stock_positions_account_id_user_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_stock_positions_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_stock_positions")),
    )
    op.create_index("ix_positions_user_id", "stock_positions", ["user_id"], unique=False)
    op.create_index(
        "uq_positions_account_symbol_ccy",
        "stock_positions",
        ["account_id", "symbol", "currency"],
        unique=True,
    )
    op.create_table(
        "stock_transactions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("type", sa.String(length=10), nullable=False),
        sa.Column("quantity", sa.Numeric(precision=20, scale=8), nullable=False),
        sa.Column("price", sa.Numeric(precision=18, scale=6), nullable=False),
        sa.Column("fees", sa.Numeric(precision=14, scale=2), server_default=sa.text("0"), nullable=False),
        sa.Column("currency", sa.CHAR(length=3), nullable=False),
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("source", sa.String(length=32), server_default="manual", nullable=False),
        sa.Column("external_ref", sa.String(length=128), nullable=True),
        sa.Column("cash_amount", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("import_batch_id", sa.Uuid(), nullable=True),
        sa.CheckConstraint(
            "type IN ('buy', 'sell', 'dividend', 'fee', 'deposit', 'withdrawal', 'interest')",
            name=op.f("ck_stock_transactions_type"),
        ),
        sa.ForeignKeyConstraint(
            ["account_id", "user_id"],
            ["accounts.id", "accounts.user_id"],
            name=op.f("fk_stock_transactions_account_id_user_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["import_batch_id", "user_id"],
            ["import_batches.id", "import_batches.user_id"],
            name=op.f("fk_stock_transactions_import_batch_id_user_id_import_batches"),
            ondelete="SET NULL (import_batch_id)",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_stock_transactions_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_stock_transactions")),
    )
    op.create_index(
        "ix_trades_account_executed", "stock_transactions", ["account_id", "executed_at"], unique=False
    )
    op.create_index("ix_trades_import_batch", "stock_transactions", ["import_batch_id"], unique=False)
    op.create_index(
        "uq_trades_external_ref",
        "stock_transactions",
        ["user_id", "account_id", "source", "external_ref"],
        unique=True,
        postgresql_where=sa.text("external_ref IS NOT NULL"),
    )
    op.create_table(
        "categorization_rules",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("merchant_id", sa.Uuid(), nullable=True),
        sa.Column("category_id", sa.Uuid(), nullable=True),
        sa.Column("set_kind", sa.String(length=12), nullable=True),
        sa.Column("match_field", sa.String(length=20), nullable=False),
        sa.Column("match_type", sa.String(length=8), nullable=False),
        sa.Column("pattern", sa.String(length=255), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=True),
        sa.Column("amount_min", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("amount_max", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("priority", sa.Integer(), server_default=sa.text("100"), nullable=False),
        sa.Column("created_by", sa.String(length=8), nullable=False),
        sa.Column("hit_count", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("last_hit_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("disabled_reason", sa.String(length=32), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "created_by IN ('user', 'agent', 'system')", name=op.f("ck_categorization_rules_created_by")
        ),
        sa.CheckConstraint(
            "match_field IN ('description', 'merchant_raw', 'counterparty_name', 'counterparty_iban')",
            name=op.f("ck_categorization_rules_match_field"),
        ),
        sa.CheckConstraint(
            "match_type IN ('contains', 'equals', 'prefix', 'regex')",
            name=op.f("ck_categorization_rules_match_type"),
        ),
        sa.CheckConstraint(
            "set_kind IS NULL OR set_kind IN ('regular', 'transfer', 'settlement', 'adjustment')",
            name=op.f("ck_categorization_rules_set_kind"),
        ),
        sa.ForeignKeyConstraint(
            ["account_id", "user_id"],
            ["accounts.id", "accounts.user_id"],
            name=op.f("fk_categorization_rules_account_id_user_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["category_id", "user_id"],
            ["categories.id", "categories.user_id"],
            name=op.f("fk_categorization_rules_category_id_user_id_categories"),
            ondelete="SET NULL (category_id)",
        ),
        sa.ForeignKeyConstraint(
            ["merchant_id", "user_id"],
            ["merchants.id", "merchants.user_id"],
            name=op.f("fk_categorization_rules_merchant_id_user_id_merchants"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_categorization_rules_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_categorization_rules")),
    )
    op.create_index("ix_rules_user_priority", "categorization_rules", ["user_id", "priority"], unique=False)
    op.create_table(
        "recurring_expenses",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("currency", sa.CHAR(length=3), nullable=False),
        sa.Column("frequency", sa.String(length=10), nullable=False),
        sa.Column("next_due_date", sa.Date(), nullable=False),
        sa.Column("category_id", sa.Uuid(), nullable=True),
        sa.Column("account_id", sa.Uuid(), nullable=True),
        sa.Column("merchant_id", sa.Uuid(), nullable=True),
        sa.Column("active", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "frequency IN ('weekly', 'monthly', 'quarterly', 'yearly')",
            name=op.f("ck_recurring_expenses_frequency"),
        ),
        sa.ForeignKeyConstraint(
            ["account_id", "user_id"],
            ["accounts.id", "accounts.user_id"],
            name=op.f("fk_recurring_expenses_account_id_user_id_accounts"),
            ondelete="SET NULL (account_id)",
        ),
        sa.ForeignKeyConstraint(
            ["category_id", "user_id"],
            ["categories.id", "categories.user_id"],
            name=op.f("fk_recurring_expenses_category_id_user_id_categories"),
            ondelete="SET NULL (category_id)",
        ),
        sa.ForeignKeyConstraint(
            ["merchant_id", "user_id"],
            ["merchants.id", "merchants.user_id"],
            name=op.f("fk_recurring_expenses_merchant_id_user_id_merchants"),
            ondelete="SET NULL (merchant_id)",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_recurring_expenses_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recurring_expenses")),
    )
    op.create_index("ix_recurring_user_id", "recurring_expenses", ["user_id"], unique=False)
    op.create_table(
        "transactions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=8), nullable=False),
        sa.Column("kind", sa.String(length=12), server_default="regular", nullable=False),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("booking_date", sa.Date(), nullable=True),
        sa.Column("value_date", sa.Date(), nullable=True),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("currency", sa.CHAR(length=3), nullable=False),
        sa.Column("original_amount", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("original_currency", sa.CHAR(length=3), nullable=True),
        sa.Column("fx_rate", sa.Numeric(precision=18, scale=8), nullable=True),
        sa.Column("amount_estimated", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("description", sa.Text(), server_default="", nullable=False),
        sa.Column("merchant_raw", sa.String(length=255), nullable=True),
        sa.Column("merchant", sa.String(length=255), nullable=False),
        sa.Column("merchant_id", sa.Uuid(), nullable=True),
        sa.Column("counterparty_name", sa.String(length=255), nullable=True),
        sa.Column("counterparty_iban", sa.String(length=34), nullable=True),
        sa.Column("card_last4", sa.CHAR(length=4), nullable=True),
        sa.Column("category_id", sa.Uuid(), nullable=True),
        sa.Column("category_source", sa.String(length=12), nullable=True),
        sa.Column("category_confidence", sa.Numeric(precision=4, scale=3), nullable=True),
        sa.Column("notes", sa.String(length=1000), nullable=True),
        sa.Column("notes_source", sa.String(length=8), nullable=True),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("external_ref", sa.String(length=128), nullable=True),
        sa.Column("dedup_key", sa.CHAR(length=64), nullable=True),
        sa.Column("import_batch_id", sa.Uuid(), nullable=True),
        sa.Column("card_statement_id", sa.Uuid(), nullable=True),
        sa.Column("transfer_peer_id", sa.Uuid(), nullable=True),
        sa.Column("match_confidence", sa.Numeric(precision=4, scale=3), nullable=True),
        sa.Column("needs_review", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("review_reason", sa.String(length=64), nullable=True),
        sa.Column("pending_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("void_reason", sa.String(length=32), nullable=True),
        sa.Column(
            "source_refs",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "merge_log",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "category_source IS NULL OR category_source IN ('rule', 'merchant', 'history', 'classifier', 'ai', 'agent', 'user')",
            name=op.f("ck_transactions_category_source"),
        ),
        sa.CheckConstraint(
            "kind IN ('regular', 'transfer', 'settlement', 'adjustment')", name=op.f("ck_transactions_kind")
        ),
        sa.CheckConstraint(
            "status <> 'booked' OR booking_date IS NOT NULL",
            name=op.f("ck_transactions_booked_has_booking_date"),
        ),
        sa.CheckConstraint(
            "notes_source IS NULL OR notes_source IN ('user', 'agent', 'system')",
            name=op.f("ck_transactions_notes_source"),
        ),
        sa.CheckConstraint(
            "status <> 'pending' OR pending_expires_at IS NOT NULL OR source = 'derived'",
            name=op.f("ck_transactions_pending_has_expiry"),
        ),
        sa.CheckConstraint("status IN ('pending', 'booked', 'void')", name=op.f("ck_transactions_status")),
        sa.CheckConstraint(
            "original_currency IS NULL OR original_amount IS NOT NULL",
            name=op.f("ck_transactions_original_currency_amount"),
        ),
        sa.ForeignKeyConstraint(
            ["account_id", "user_id"],
            ["accounts.id", "accounts.user_id"],
            name=op.f("fk_transactions_account_id_user_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["category_id", "user_id"],
            ["categories.id", "categories.user_id"],
            name=op.f("fk_transactions_category_id_user_id_categories"),
            ondelete="SET NULL (category_id)",
        ),
        sa.ForeignKeyConstraint(
            ["import_batch_id", "user_id"],
            ["import_batches.id", "import_batches.user_id"],
            name=op.f("fk_transactions_import_batch_id_user_id_import_batches"),
            ondelete="SET NULL (import_batch_id)",
        ),
        sa.ForeignKeyConstraint(
            ["merchant_id", "user_id"],
            ["merchants.id", "merchants.user_id"],
            name=op.f("fk_transactions_merchant_id_user_id_merchants"),
            ondelete="SET NULL (merchant_id)",
        ),
        sa.ForeignKeyConstraint(
            ["transfer_peer_id", "user_id"],
            ["transactions.id", "transactions.user_id"],
            name=op.f("fk_transactions_transfer_peer_id_user_id_transactions"),
            ondelete="SET NULL (transfer_peer_id)",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_transactions_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_transactions")),
        sa.UniqueConstraint("id", "user_id", name="uq_transactions_id_user_id"),
    )
    op.create_index("ix_txn_account_date", "transactions", ["account_id", "date"], unique=False)
    op.create_index("ix_txn_card_statement_id", "transactions", ["card_statement_id"], unique=False)
    op.create_index("ix_txn_category_id", "transactions", ["category_id"], unique=False)
    op.create_index("ix_txn_import_batch_id", "transactions", ["import_batch_id"], unique=False)
    op.create_index("ix_txn_merchant_id", "transactions", ["merchant_id"], unique=False)
    op.create_index(
        "ix_txn_pending_match",
        "transactions",
        ["account_id", "amount"],
        unique=False,
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.create_index(
        "ix_txn_review", "transactions", ["user_id"], unique=False, postgresql_where=sa.text("needs_review")
    )
    op.create_index(
        "ix_txn_user_date", "transactions", ["user_id", sa.literal_column("date DESC")], unique=False
    )
    op.create_index(
        "uq_txn_dedup_key",
        "transactions",
        ["user_id", "account_id", "source", "dedup_key"],
        unique=True,
        postgresql_where=sa.text("dedup_key IS NOT NULL"),
    )
    op.create_index(
        "uq_txn_external_ref",
        "transactions",
        ["user_id", "account_id", "source", "external_ref"],
        unique=True,
        postgresql_where=sa.text("external_ref IS NOT NULL"),
    )
    op.create_table(
        "card_statements",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("card_account_id", sa.Uuid(), nullable=False),
        sa.Column("bank_transaction_id", sa.Uuid(), nullable=True),
        sa.Column("card_payment_transaction_id", sa.Uuid(), nullable=True),
        sa.Column("bill_date", sa.Date(), nullable=False),
        sa.Column("amount_due", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("items_total", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("covered_from", sa.Date(), nullable=True),
        sa.Column("covered_to", sa.Date(), nullable=True),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("difference", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "status IN ('matched', 'mismatch', 'manual')", name=op.f("ck_card_statements_status")
        ),
        sa.ForeignKeyConstraint(
            ["bank_transaction_id", "user_id"],
            ["transactions.id", "transactions.user_id"],
            name=op.f("fk_card_statements_bank_transaction_id_user_id_transactions"),
            ondelete="SET NULL (bank_transaction_id)",
        ),
        sa.ForeignKeyConstraint(
            ["card_account_id", "user_id"],
            ["accounts.id", "accounts.user_id"],
            name=op.f("fk_card_statements_card_account_id_user_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["card_payment_transaction_id", "user_id"],
            ["transactions.id", "transactions.user_id"],
            name="fk_card_statements_card_payment_txn_id_user_id_transactions",
            ondelete="SET NULL (card_payment_transaction_id)",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_card_statements_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_card_statements")),
        sa.UniqueConstraint("id", "user_id", name="uq_card_statements_id_user_id"),
    )
    op.create_index(
        "ix_card_statements_card_date",
        "card_statements",
        ["card_account_id", sa.literal_column("bill_date DESC")],
        unique=False,
    )
    op.create_index(
        "uq_card_statements_bank_txn",
        "card_statements",
        ["bank_transaction_id"],
        unique=True,
        postgresql_where=sa.text("bank_transaction_id IS NOT NULL"),
    )
    # transactions and card_statements reference each other: this FK is added last.
    op.create_foreign_key(
        "fk_transactions_card_statement_id_user_id_card_statements",
        "transactions",
        "card_statements",
        ["card_statement_id", "user_id"],
        ["id", "user_id"],
        ondelete="SET NULL (card_statement_id)",
    )
    op.create_table(
        "notifications",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=True),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("external_id", sa.String(length=255), nullable=False),
        sa.Column("event_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("currency", sa.CHAR(length=3), nullable=True),
        sa.Column("merchant_raw", sa.String(length=255), nullable=True),
        sa.Column("card_last4", sa.CHAR(length=4), nullable=True),
        sa.Column("account_label", sa.String(length=64), nullable=True),
        sa.Column("balance_after", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("status_reason", sa.String(length=64), nullable=True),
        sa.Column("transaction_id", sa.Uuid(), nullable=True),
        sa.Column("parser_version", sa.SmallInteger(), nullable=False),
        sa.Column("raw_text_enc", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending_created', 'matched', 'linked_booked', 'duplicate', 'unparsed', 'unrouted', 'ignored')",
            name=op.f("ck_notifications_status"),
        ),
        sa.ForeignKeyConstraint(
            ["account_id", "user_id"],
            ["accounts.id", "accounts.user_id"],
            name=op.f("fk_notifications_account_id_user_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["transaction_id", "user_id"],
            ["transactions.id", "transactions.user_id"],
            name=op.f("fk_notifications_transaction_id_user_id_transactions"),
            ondelete="SET NULL (transaction_id)",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_notifications_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_notifications")),
        sa.UniqueConstraint("id", "user_id", name="uq_notifications_id_user_id"),
    )
    op.create_index("ix_notifications_transaction_id", "notifications", ["transaction_id"], unique=False)
    op.create_index("ix_notifications_user_status", "notifications", ["user_id", "status"], unique=False)
    op.create_index(
        "uq_notifications_source_id", "notifications", ["user_id", "source", "external_id"], unique=True
    )
    op.create_table(
        "balance_observations",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("balance", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("import_batch_id", sa.Uuid(), nullable=True),
        sa.Column("notification_id", sa.Uuid(), nullable=True),
        sa.Column("ledger_balance", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("difference", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.CheckConstraint(
            "source IN ('statement_open', 'statement_close', 'notification', 'manual')",
            name=op.f("ck_balance_observations_source"),
        ),
        sa.ForeignKeyConstraint(
            ["account_id", "user_id"],
            ["accounts.id", "accounts.user_id"],
            name=op.f("fk_balance_observations_account_id_user_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["import_batch_id", "user_id"],
            ["import_batches.id", "import_batches.user_id"],
            name=op.f("fk_balance_observations_import_batch_id_user_id_import_batches"),
            ondelete="SET NULL (import_batch_id)",
        ),
        sa.ForeignKeyConstraint(
            ["notification_id", "user_id"],
            ["notifications.id", "notifications.user_id"],
            name=op.f("fk_balance_observations_notification_id_user_id_notifications"),
            ondelete="SET NULL (notification_id)",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_balance_observations_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_balance_observations")),
    )
    op.create_index(
        "ix_balance_obs_account_observed",
        "balance_observations",
        ["account_id", sa.literal_column("observed_at DESC")],
        unique=False,
    )

    op.create_table(
        "transaction_splits",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("transaction_id", sa.Uuid(), nullable=False),
        sa.Column("category_id", sa.Uuid(), nullable=False),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("note", sa.String(length=200), nullable=True),
        sa.Column("position", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
        sa.CheckConstraint("amount <> 0", name=op.f("ck_transaction_splits_amount_nonzero")),
        sa.ForeignKeyConstraint(
            ["transaction_id", "user_id"],
            ["transactions.id", "transactions.user_id"],
            name=op.f("fk_transaction_splits_transaction_id_user_id_transactions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["category_id", "user_id"],
            ["categories.id", "categories.user_id"],
            name=op.f("fk_transaction_splits_category_id_user_id_categories"),
            ondelete="NO ACTION",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_transaction_splits_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_transaction_splits")),
    )
    op.create_index("ix_splits_category_id", "transaction_splits", ["category_id"], unique=False)
    op.create_index("ix_splits_transaction_id", "transaction_splits", ["transaction_id"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_splits_transaction_id", table_name="transaction_splits")
    op.drop_index("ix_splits_category_id", table_name="transaction_splits")
    op.drop_table("transaction_splits")
    op.drop_index("ix_login_failures_last_failed_at", table_name="login_failures")
    op.drop_table("login_failures")
    op.drop_constraint(
        "fk_transactions_card_statement_id_user_id_card_statements", "transactions", type_="foreignkey"
    )
    op.drop_index("ix_balance_obs_account_observed", table_name="balance_observations")
    op.drop_table("balance_observations")
    op.drop_index("uq_notifications_source_id", table_name="notifications")
    op.drop_index("ix_notifications_user_status", table_name="notifications")
    op.drop_index("ix_notifications_transaction_id", table_name="notifications")
    op.drop_table("notifications")
    op.drop_index(
        "uq_card_statements_bank_txn",
        table_name="card_statements",
        postgresql_where=sa.text("bank_transaction_id IS NOT NULL"),
    )
    op.drop_index("ix_card_statements_card_date", table_name="card_statements")
    op.drop_table("card_statements")
    op.drop_index(
        "uq_txn_external_ref", table_name="transactions", postgresql_where=sa.text("external_ref IS NOT NULL")
    )
    op.drop_index(
        "uq_txn_dedup_key", table_name="transactions", postgresql_where=sa.text("dedup_key IS NOT NULL")
    )
    op.drop_index("ix_txn_user_date", table_name="transactions")
    op.drop_index("ix_txn_review", table_name="transactions", postgresql_where=sa.text("needs_review"))
    op.drop_index(
        "ix_txn_pending_match", table_name="transactions", postgresql_where=sa.text("status = 'pending'")
    )
    op.drop_index("ix_txn_merchant_id", table_name="transactions")
    op.drop_index("ix_txn_import_batch_id", table_name="transactions")
    op.drop_index("ix_txn_category_id", table_name="transactions")
    op.drop_index("ix_txn_card_statement_id", table_name="transactions")
    op.drop_index("ix_txn_account_date", table_name="transactions")
    op.drop_table("transactions")
    op.drop_index("ix_recurring_user_id", table_name="recurring_expenses")
    op.drop_table("recurring_expenses")
    op.drop_index("ix_rules_user_priority", table_name="categorization_rules")
    op.drop_table("categorization_rules")
    op.drop_index(
        "uq_trades_external_ref",
        table_name="stock_transactions",
        postgresql_where=sa.text("external_ref IS NOT NULL"),
    )
    op.drop_index("ix_trades_import_batch", table_name="stock_transactions")
    op.drop_index("ix_trades_account_executed", table_name="stock_transactions")
    op.drop_table("stock_transactions")
    op.drop_index("uq_positions_account_symbol_ccy", table_name="stock_positions")
    op.drop_index("ix_positions_user_id", table_name="stock_positions")
    op.drop_table("stock_positions")
    op.drop_index("ix_savings_goals_user_id", table_name="savings_goals")
    op.drop_table("savings_goals")
    op.drop_index("uq_snapshots", table_name="portfolio_snapshots", postgresql_nulls_not_distinct=True)
    op.drop_table("portfolio_snapshots")
    op.drop_index("uq_merchants_user_name", table_name="merchants")
    op.drop_table("merchants")
    op.drop_index("uq_import_profiles_user_name", table_name="import_profiles")
    op.drop_table("import_profiles")
    op.drop_index("uq_import_batches_file", table_name="import_batches")
    op.drop_index("ix_import_batches_account_period", table_name="import_batches")
    op.drop_table("import_batches")
    op.drop_index("ix_budgets_user_id", table_name="budgets")
    op.drop_table("budgets")
    op.drop_index("uq_agent_undo_token", table_name="agent_undo")
    op.drop_index("ix_agent_undo_user_created", table_name="agent_undo")
    op.drop_index("ix_agent_undo_expires", table_name="agent_undo")
    op.drop_table("agent_undo")
    op.drop_index("uq_agent_idempotency_key", table_name="agent_idempotency")
    op.drop_index("ix_agent_idempotency_created", table_name="agent_idempotency")
    op.drop_table("agent_idempotency")
    op.drop_index("ix_audit_log_user_created", table_name="audit_log")
    op.drop_index("ix_audit_log_entity", table_name="audit_log")
    op.drop_table("audit_log")
    op.drop_index("uq_watchlist_user_symbol", table_name="watchlist_items")
    op.drop_index("ix_watchlist_items_user_id", table_name="watchlist_items")
    op.drop_table("watchlist_items")
    op.drop_index("uq_user_settings_user_key", table_name="user_settings")
    op.drop_table("user_settings")
    op.drop_table("holding_colors")
    op.drop_index("uq_symbol_class_user_symbol", table_name="symbol_classifications")
    op.drop_table("symbol_classifications")
    op.drop_index("uq_sessions_token_hash", table_name="sessions")
    op.drop_index("ix_sessions_user_id", table_name="sessions")
    op.drop_index("ix_sessions_expires_at", table_name="sessions")
    op.drop_table("sessions")
    op.drop_index("uq_recovery_codes_user_hash", table_name="recovery_codes")
    op.drop_table("recovery_codes")
    op.drop_index("ix_milestones_user_id", table_name="milestones")
    op.drop_table("milestones")
    op.drop_index("uq_mail_cursors_user_mailbox", table_name="mail_cursors")
    op.drop_table("mail_cursors")
    op.drop_index("ix_job_runs_user_id", table_name="job_runs")
    op.drop_index("ix_job_runs_job_started", table_name="job_runs")
    op.drop_table("job_runs")
    op.drop_index(
        "uq_categories_user_parent_name", table_name="categories", postgresql_nulls_not_distinct=True
    )
    op.drop_index("ix_categories_parent_id", table_name="categories")
    op.drop_table("categories")
    op.drop_index("uq_agent_keys_key_hash", table_name="agent_keys")
    op.drop_index("ix_agent_keys_user_id", table_name="agent_keys")
    op.drop_table("agent_keys")
    op.drop_index("uq_accounts_user_name", table_name="accounts")
    op.drop_index(
        "uq_accounts_user_iban", table_name="accounts", postgresql_where=sa.text("iban IS NOT NULL")
    )
    op.drop_index(
        "uq_accounts_user_card", table_name="accounts", postgresql_where=sa.text("card_last4 IS NOT NULL")
    )
    op.drop_index("ix_accounts_user_id", table_name="accounts")
    op.drop_index("ix_accounts_settlement_account_id", table_name="accounts")
    op.drop_table("accounts")
    op.drop_index("uq_users_public_share_token", table_name="users")
    op.drop_index("uq_users_email", table_name="users")
    op.drop_table("users")
    op.drop_table("quotes")
    op.drop_table("daily_closes")
