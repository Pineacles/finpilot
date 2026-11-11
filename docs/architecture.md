# Architecture

## Overview

```mermaid
graph TD
    Browser --> Next["Next.js (App Router)"]
    Next -->|"/api/* proxy route"| API["FastAPI"]
    Agent["Personal AI agent"] -->|"X-API-Key, /api/agent/*"| API
    API --> Services["Service layer"]
    Services --> DB[(PostgreSQL)]
    Gmail["Gmail scheduler"] -.-> Services
    Services --> Yahoo["Yahoo Finance quotes"]
    Services --> LLM["LLM categorization fallback"]
```

The browser only talks to Next.js. `frontend/src/app/api/[...path]/route.ts` proxies same-origin
requests to the API, so there is no cross-origin traffic. Route handlers in
`backend/app/api/endpoints/` are thin; the logic lives in `backend/app/services/`, which both the
dashboard routes and the agent routes call, so the two cannot drift. A background scheduler
(Gmail poll) starts in the FastAPI lifespan handler in `app/main.py`.

## Backend layout

- `api/endpoints/`: `auth`, `dashboard` (overview, accounts), `transactions`, `finance` (budgets,
  goals, milestones, recurring, cashflow), `portfolio`, `watchlist`, `merchants`, `categorize`,
  `csv_import`, `stats`, `sync`, `user_settings`, `portfolio_sharing`
  (public share), `docs` and the three `agent*` routers.
- `services/`: import parsers (`csv_import`, `camt053`, `pdf_import`, `mapped_import`),
  categorization (`categorize`, `classifier`, `merchant_service`, `defaults`), `settlement`,
  `recurring_detection`, `portfolio_service`, `prices`, `currency`, `classification`,
  `stats_service`, `budget_service`, `gmail_poller`, `url_guard`, `settings`.
- `connectors/`: pure statement parsers (no database, network or clock) behind one contract in
  `base.py`: `valiant_camt053`, `valiant_csv`, `viseca_csv`, `postfinance_csv`, `postfinance_pdf`,
  `generic_csv`. `registry.py` sniffs the connector from file content and hides the ones listed in
  `CONNECTORS_DISABLED`. The `services/` import parsers stay until the statement pipeline replaces them.
- `cli/`: `python -m app.cli`, the operator commands (create, delete and unlock users, reset
  passwords, TOTP, agent keys, optional `demo-data`). Thin wrappers: the logic is in
  `services/auth/admin.py` and `services/auth/agent_keys.py`, so a UI can reuse it. Passwords come
  from a prompt or stdin, never from arguments, and every command writes an audit row with
  `actor_kind = 'cli'`.
- `core/`: settings, async DB session, argon2id password hashing, session, CSRF, TOTP and agent-key helpers, Fernet encryption for stored
  secrets, trusted client-IP resolution for rate limiting.

## Data model

Every table except `quotes` is scoped to a user, and deleting the `users` row removes everything
the user owns. Ids are native Postgres `uuid`; money columns are `NUMERIC`. The full column,
constraint and index list is in `docs/revival-plan.md`, section A.

| Table | Purpose |
|---|---|
| `users`, `sessions`, `recovery_codes` | Login, TOTP state, server-side sessions, base currency, public-portfolio token |
| `agent_keys`, `audit_log` | Scoped API keys (only a sha256 hash is stored) and the record of agent, ingest and CLI writes |
| `accounts`, `balance_observations` | Bank, card, broker and cash accounts; balances reported by sources, used as checks |
| `transactions` | The ledger: pending, booked or void rows with category, merchant and source reference |
| `import_batches`, `notifications`, `card_statements`, `mail_cursors` | Statement uploads, live notification inbox, card bills, mailbox position |
| `categories`, `merchants`, `categorization_rules` | Category tree, merchants and the rules that match them |
| `budgets`, `savings_goals`, `milestones`, `recurring_expenses` | Planning data |
| `stock_positions`, `stock_transactions`, `portfolio_snapshots` | Holdings, trades, value history |
| `quotes` | Latest market price per symbol (market data, not user-owned) |
| `symbol_classifications` | Asset type per symbol (auto, user or agent override) |
| `watchlist_items` | Tracked tickers |
| `import_profiles` | Saved column mappings for generic CSV import |
| `user_settings` | Per-user key/value settings; sensitive values are encrypted at rest |
| `job_runs` | One row per background job run (for example the Gmail poll) |

Schema changes go through Alembic (`backend/alembic/versions`, notes in
`backend/MIGRATIONS.md`).

## Categorization pipeline

Keyword rules, merchant table, past transactions, per-user classifier, and only then the LLM.
Each result records its source in `transactions.category_source`, and manual corrections feed the
merchant rules and classifier.

## Frontend

Routes: `/` (widget dashboard), `/portfolio`, `/transactions`, `/stats`, `/budgets`, `/goals`,
`/categories`, `/merchants`, `/settings`, `/login`, and
`/p/[token]` for the public portfolio view. Server state goes through TanStack Query hooks in
`src/hooks/queries.ts`.

## Deployment

`docker compose` runs three services (plus an optional fourth), all on one private network:

| service | image | notes |
|---|---|---|
| `db` | `postgres:17-alpine` (pinned by digest) | no host port; data in the `pgdata` volume |
| `api` | `backend/Dockerfile` (python 3.12-slim, digest pinned) | `docker/entrypoint.sh` runs `alembic upgrade head`, then `exec uvicorn` with **one** worker (the rate limiter and jobs are in process); non-root uid 10001 |
| `web` | `frontend/Dockerfile` (node 22-alpine, digest pinned, Next.js `output: "standalone"`) | `node server.js` as user `node`; `src/proxy.ts` sets the per-request CSP nonce and headers at runtime; forwards `/api/*` to `api` |
| `backup` (profile `backup`) | `backup/Dockerfile` | scheduled `pg_dump`, encrypted with an age public key, daily/weekly/monthly retention, own `backups` volume |

Every service runs with `no-new-privileges`, all capabilities dropped (`db` adds back the five its
entrypoint needs), a read-only root filesystem, tmpfs for `/tmp` and named volumes only where it
must write (`pgdata`, `classifier_models`, `backups`), and CPU and memory limits. Published ports
(`API_PORT`, `WEB_PORT`) bind to `BIND_HOST`, default `127.0.0.1`; the web port is the only one a
browser or reverse proxy needs, the API port exists for local tools such as the agent. Containers
have health checks and `depends_on` waits for them (`db` then `api` then `web`).

`scripts/smoke.sh` is the fresh-install test: it generates a `.env`, starts the stack under a
throwaway compose project on loopback ports 18120 and 13120, drives it through the web port and
removes everything again. CI runs it as the `smoke` job.

## Security notes

Ports bind to loopback by default, login and sensitive routes are rate limited using a
trusted-proxy-aware client IP, user-supplied AI and search URLs pass an SSRF guard, and stored
Gmail, AI and agent credentials are always encrypted with `TOKEN_ENCRYPTION_KEY` (there is no plaintext
mode) and the settings API only ever returns the constant mask `********` for them. Production is the
default environment and refuses to start without an encryption key, https `APP_ORIGINS` and secure
cookies; interactive docs and `/openapi.json` exist only in development, `/api/docs/agent*` needs an
agent key or a session, and the public share routes are rate limited and bounded.

## Background jobs

One in-process runner (`backend/app/jobs/runner.py`) starts with the API when `JOBS_ENABLED=true`.
It holds a Postgres advisory lock, so a second process waits instead of double-running. Jobs
(`portfolio_snapshot`, `quotes_refresh`, `classifier_train`, `classifier_train_queued`,
`session_cleanup`, `raw_purge`, `backup_check`) each run in their own session with a timeout and a
`job_runs` row that never holds amounts, names, mail text or secrets. A run missed while the app was
down happens once. `python -m app.cli run-job <name>` runs one job now. `/health` is liveness only;
`/health/ready` reports ok or fail for database, migrations, runner heartbeat and backup freshness
(a setup without the backup profile reports ok: "not configured" is not a failure).
