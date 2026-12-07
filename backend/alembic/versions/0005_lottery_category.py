"""Add the default category "Lottery & Gambling" (under Entertainment) and a Swisslos merchant.

New installs get both from `app.services.defaults`; this revision gives existing users the same,
without touching anything they already have: a category or merchant that exists by name is kept, and
no transaction is recategorized.

Revision ID: 0005
Revises: 0004
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        INSERT INTO categories (id, user_id, name, type, parent_id, color_index, is_system, sort_order)
        SELECT gen_random_uuid(), u.id, 'Lottery & Gambling', 'expense', e.id,
               (SELECT i FROM generate_series(0, 5) AS i
                 ORDER BY (SELECT count(*) FROM categories c2
                            WHERE c2.user_id = u.id AND c2.color_index = i), i
                 LIMIT 1),
               false, 0
          FROM users u
          LEFT JOIN categories e
            ON e.user_id = u.id AND e.name = 'Entertainment' AND e.parent_id IS NULL
         WHERE NOT EXISTS (
               SELECT 1 FROM categories c
                WHERE c.user_id = u.id AND c.name = 'Lottery & Gambling')
        """
    )
    op.execute(
        """
        INSERT INTO merchants (id, user_id, name, default_category_id, is_system)
        SELECT gen_random_uuid(), c.user_id, 'Swisslos', c.id, true
          FROM categories c
         WHERE c.name = 'Lottery & Gambling'
           AND NOT EXISTS (
               SELECT 1 FROM merchants m WHERE m.user_id = c.user_id AND m.name = 'Swisslos')
        """
    )
    op.execute(
        """
        INSERT INTO categorization_rules
               (id, user_id, merchant_id, match_field, match_type, pattern, created_by)
        SELECT gen_random_uuid(), m.user_id, m.id, 'description', 'contains', 'swisslos', 'system'
          FROM merchants m
         WHERE m.name = 'Swisslos'
           AND NOT EXISTS (
               SELECT 1 FROM categorization_rules r
                WHERE r.merchant_id = m.id AND r.pattern = 'swisslos')
        """
    )


def downgrade() -> None:
    """Remove what upgrade added, but never a category that lines or budgets already use."""
    op.execute(
        """
        DELETE FROM merchants m
         WHERE m.name = 'Swisslos' AND m.is_system
           AND m.default_category_id IN (SELECT id FROM categories WHERE name = 'Lottery & Gambling')
        """
    )
    op.execute(
        """
        DELETE FROM categories c
         WHERE c.name = 'Lottery & Gambling'
           AND NOT EXISTS (SELECT 1 FROM transactions t WHERE t.category_id = c.id)
           AND NOT EXISTS (SELECT 1 FROM categorization_rules r WHERE r.category_id = c.id)
           AND NOT EXISTS (SELECT 1 FROM budgets b WHERE b.category_id = c.id)
        """
    )
