"""Add the default category "Lottery & Gambling" (under Entertainment) and a Swisslos merchant.

New installs get both from `app.services.defaults`; this revision gives existing users the same,
without touching anything they already have:

- a user who already has a category of that name (even two, under different parents) gets none;
- the Swisslos merchant is added only for a user with no merchant of that name and none with a
  "swisslos" pattern, and points at ONE category per user (an expense under Entertainment first,
  then any expense, then the oldest);
- its pattern rule is added only for the merchants this revision created;
- no transaction is recategorized.

What this revision inserts is marked so the downgrade removes exactly that: a category with
`is_system = true` (the seed never sets it on categories) and a merchant whose `created_at` is the
fixed MARK timestamp (seeded and user-made merchants carry the time they were created).

Revision ID: 0005
Revises: 0004
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MARK = "2026-12-07 00:00:00+00"


def upgrade() -> None:
    op.execute(
        """
        INSERT INTO categories (id, user_id, name, type, parent_id, color_index, is_system, sort_order)
        SELECT gen_random_uuid(), u.id, 'Lottery & Gambling', 'expense', e.id,
               (SELECT i FROM generate_series(0, 5) AS i
                 ORDER BY (SELECT count(*) FROM categories c2
                            WHERE c2.user_id = u.id AND c2.color_index = i), i
                 LIMIT 1),
               true, 0
          FROM users u
          LEFT JOIN categories e
            ON e.user_id = u.id AND e.name = 'Entertainment' AND e.parent_id IS NULL
         WHERE NOT EXISTS (
               SELECT 1 FROM categories c
                WHERE c.user_id = u.id AND c.name = 'Lottery & Gambling')
        """
    )
    op.execute(
        f"""
        INSERT INTO merchants (id, user_id, name, default_category_id, is_system, created_at)
        SELECT gen_random_uuid(), pick.user_id, 'Swisslos', pick.id, true, '{MARK}'
          FROM (
               SELECT DISTINCT ON (c.user_id) c.user_id, c.id
                 FROM categories c
                 LEFT JOIN categories p ON p.id = c.parent_id AND p.user_id = c.user_id
                WHERE c.name = 'Lottery & Gambling'
                ORDER BY c.user_id,
                         (c.type = 'expense' AND p.name = 'Entertainment') DESC,
                         (c.type = 'expense') DESC,
                         c.id
               ) AS pick
         WHERE NOT EXISTS (
               SELECT 1 FROM merchants m
                WHERE m.user_id = pick.user_id AND m.name = 'Swisslos')
           AND NOT EXISTS (
               SELECT 1 FROM categorization_rules r
                WHERE r.user_id = pick.user_id AND r.merchant_id IS NOT NULL
                  AND lower(r.pattern) LIKE '%swisslos%')
        """  # noqa: S608 - MARK is a constant of this file
    )
    op.execute(
        f"""
        INSERT INTO categorization_rules
               (id, user_id, merchant_id, match_field, match_type, pattern, created_by)
        SELECT gen_random_uuid(), m.user_id, m.id, 'description', 'contains', 'swisslos', 'system'
          FROM merchants m
         WHERE m.name = 'Swisslos' AND m.is_system AND m.created_at = '{MARK}'
           AND NOT EXISTS (
               SELECT 1 FROM categorization_rules r WHERE r.merchant_id = m.id)
        """  # noqa: S608 - MARK is a constant of this file
    )


def downgrade() -> None:
    """Remove only what upgrade inserted, and never a category that lines, rules or budgets use."""
    op.execute(
        f"""
        DELETE FROM merchants
         WHERE name = 'Swisslos' AND is_system AND created_at = '{MARK}'
        """  # noqa: S608 - MARK is a constant of this file
    )
    op.execute(
        """
        DELETE FROM categories c
         WHERE c.name = 'Lottery & Gambling' AND c.is_system
           AND NOT EXISTS (SELECT 1 FROM transactions t WHERE t.category_id = c.id)
           AND NOT EXISTS (SELECT 1 FROM categorization_rules r WHERE r.category_id = c.id)
           AND NOT EXISTS (SELECT 1 FROM merchants m WHERE m.default_category_id = c.id)
           AND NOT EXISTS (SELECT 1 FROM budgets b WHERE b.category_id = c.id)
        """
    )
