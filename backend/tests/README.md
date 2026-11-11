# Backend tests

DB tests run against a real Postgres, not SQLite.

```
docker compose -f docker-compose.test.yml up -d     # from the repository root
export TEST_DATABASE_URL=postgresql+asyncpg://finpilot_test:finpilot_test@127.0.0.1:55432/finpilot_test
cd backend && python -m pytest tests -q
```

The test database is throwaway (tmpfs, bound to 127.0.0.1:55432 only). The
session starts with `DROP SCHEMA public CASCADE`, so never point
`TEST_DATABASE_URL` at a database you care about.

Without `TEST_DATABASE_URL`, pure unit tests still run and tests that use the
`db` fixture fail with instructions. Select only the pure ones with
`-m "not db"`.

## Fixtures (`tests/conftest.py`)

- `engine`: session scoped, rebuilds the schema once with `alembic upgrade head`.
- `db`: per-test `AsyncSession` inside an outer transaction with savepoints.
  Code under test may call `commit()`; everything is rolled back afterwards.
  Tests using it are marked `db` automatically.
- `user`: factory, `await user(email=...)`; the result has `raw_password` and
  `raw_api_key`.
- `client`: `httpx.AsyncClient` on the ASGI app with `get_db` overridden. The
  app lifespan is not run, so no background jobs start.
- `auth_client`, `agent_client(scope)`: authenticated clients.

Rows that reference other rows (foreign keys) must reference rows that exist:
create the user, account, and so on first.
