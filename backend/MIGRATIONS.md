# Database migrations

Schema is managed by Alembic (`backend/alembic/`). The ORM models in
`backend/app/models/` are the source of truth, and the migrations must produce
exactly the schema the models describe.

## One baseline, fresh databases only

The migration history is squashed into a single baseline,
`alembic/versions/0001_baseline.py`. It creates the whole base schema as the models
describe it: every table, column type (native `uuid`,
`NUMERIC` money), CHECK constraint, partial unique index and
`NULLS NOT DISTINCT` index. Later revisions (`0002` and up) change that baseline step by step.

There is no data migration from the earlier migration chain and no upgrade path
for databases created by it. A database must be empty before the baseline runs.
Create a new database and run:

```bash
cd backend
alembic upgrade head
```

The `api` container does this on boot. Requires PostgreSQL 15 or newer
(`NULLS NOT DISTINCT`); the project uses 17.

## Changing the schema

1. Change the models.
2. Generate a revision against an empty, migrated database and review it by hand:

   ```bash
   alembic revision --autogenerate -m "short description"
   ```

   Autogenerate does not see everything. Check partial index predicates, CHECK
   constraints, server defaults and the order of dependent tables. Keep the
   revision free of ORM-only type options (`asdecimal`).
3. Run `alembic upgrade head`, then `alembic check` (it must report no new
   operations), then `alembic downgrade -1` and `alembic upgrade head` again.

`tests/migrations/test_baseline.py` runs the same checks in CI: the migrated
schema must match the models (`compare_metadata` with type comparison), and
`downgrade base` followed by `upgrade head` must work.

## Notes on the baseline

- Enumerations are `varchar` plus a CHECK constraint, not Postgres ENUM types,
  so adding a value is one `ALTER TABLE ... DROP/ADD CONSTRAINT`.
- `transactions` and `card_statements` reference each other. The baseline
  creates `transactions` first and adds the `transactions.card_statement_id`
  foreign key after `card_statements` exists; the downgrade drops it first.
- Ownership is enforced by the database: `accounts`, `categories`, `merchants`, `transactions`,
  `import_batches`, `notifications` and `card_statements` have `UNIQUE (id, user_id)`, and every
  reference to them is a composite FK `(x_id, user_id)`. Nullable references that use SET NULL are
  declared `ON DELETE SET NULL (x_id)` (Postgres 15+) so `user_id` is never cleared.
- `agent_idempotency` keeps what an agent write answered for an `Idempotency-Key` (hashes of the key and
  of the request, 24 hours); it is part of the baseline because no data exists to migrate.
- `audit_log.user_id` is nullable with `ON DELETE SET NULL`; `actor_email` keeps who a row was about.
- Every user-owned table cascades from `users`, so deleting a user is one
  `DELETE FROM users` (see `tests/models/test_constraints.py`).
- The test harness runs `alembic upgrade head` once per session on a freshly
  recreated `public` schema (`tests/conftest.py`).
