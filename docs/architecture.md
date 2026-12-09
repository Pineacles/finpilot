# Architecture

## Overview

```mermaid
graph TD
    Browser --> Next["Next.js (App Router)"]
    Next -->|"/api/* proxy route"| API["FastAPI"]
    Agent["Personal AI agent"] -->|"X-API-Key, /api/agent/*"| API
    API --> Services["Service layer"]
    Services --> DB[(PostgreSQL)]
    Mail["Mail reader (job mail_poll)"] -.-> Services
    Services --> Yahoo["Yahoo Finance quotes"]
    Services --> LLM["LLM categorization fallback"]
```

The browser only talks to Next.js. `frontend/src/app/api/[...path]/route.ts` proxies same-origin
requests to the API, so there is no cross-origin traffic. Route handlers in
`backend/app/api/endpoints/` are thin; the logic lives in `backend/app/services/`, which both the
dashboard routes and the agent routes call, so the two cannot drift. The job runner
(which includes the `mail_poll` job) starts in the FastAPI lifespan handler in `app/main.py`.

## Backend layout

- `api/endpoints/`: `auth`, `dashboard` (overview, accounts), `transactions`, `finance` (budgets,
  goals, milestones, recurring, cashflow), `portfolio`, `watchlist`, `merchants`, `categorize`,
  `csv_import` (the old import routes, same response keys), `imports` (`/api/imports`),
  `connectors`, `review`, `stats`, `sync`, `user_settings`, `portfolio_holdings`, `portfolio_sharing`
  (public share), `portfolio_import` (broker export import), `docs`, and the `agent/` package (the agent API, one router per area).
- `services/`: `imports` (upload entry point and batch history), categorization (`categorization`
  rule chain, `rules`, `ai_categorize`, `classifier`, `merchant_service`, `defaults`), `review`,
  `accounts` (balances), `stats`, `recurring_detection`, `portfolio`, `market`, `budget_service`,
  `url_guard`, `settings`.
- Session routes added for the redesigned frontend (all browser session, cookie and CSRF check, rows
  scoped to the user):
  - `GET /api/dashboard/month-summary`: the month tile. Spent this month (booked and pending,
    transfers and card bill settlements out), card bills owed per card (the `owed` logic of
    `services/accounts.card_owed`), fixed items due before payday (recurring expenses), safe to
    spend. Needs the settings `payday` (1 to 31; weekend moves to the Friday before, short months
    clamp) and `monthly_spending_plan`; unset ones come back null and are listed in `needs_setup`.
    **Pay-period rule:** safe to spend = plan - spent in the pay period - fixed items still due, where
    the pay period runs from the effective payday on or before today (`period_start`) to the next
    effective payday, spending covers `period_start` up to today (`spent_period`) and still-due items
    cover today up to, not including, the next payday. The calendar-month `spent` stays beside it.
    A recurring item already booked in the period (same merchant or name, amount within the
    recurring-detection tolerance) is not counted as still due. The next payday is searched over
    the months around today, so a weekend-moved payday that falls into the current month is found.
    Code: `services/month_summary.py`.
  - `GET /api/dashboard/accounts/reconcile-status`: balanced, unverified, gap or mismatch per bank and
    card account with the statements behind it, read from what `ingest/reconcile.py` and the card
    bills already store (`services/reconcile_status.py`).
  - `GET /api/dashboard/portfolio/holdings/{symbol}?range=1D|1W|1M|1Y|ALL`: one holding with units,
    value, average cost, cost basis, P/L, today's change, weight, dividends, the price series and
    its trades and dividends as chart markers (`services/portfolio/holding.py`). 1W, 1M, 1Y and ALL
    read the stored `daily_closes` (backfilled from the price feed whenever the earliest stored close
    is later than the range start, at most daily after a success and hourly after a failure; kept
    current by the quotes job, which dates a close by the quote's market time so weekends and
    holidays get no row, and the feed overwrites quote rows of past days); a sparse stored series
    gives way to the feed when the feed has more points. 1D is intraday and comes from the feed. When
    neither has data it falls back to trade prices and says so.
  - Currency rules of every portfolio figure (`services/portfolio/valuation.py`): prices, average cost
    and quantities stay in the instrument currency; `market_value`, `unrealized_pnl`, `total_*`,
    `cost_basis`, `today_change` are in the base currency, converted with one rate per currency per
    request, the spot Yahoo pair `XXXYYY=X` (`market.currency.get_fx_rate`, five-minute cache, the
    reverse pair inverted, a stale cached rate with a warning, never 1.0). **Cost basis rule**
    (`services/portfolio/cost_basis.py`): the basis is kept in the base currency from the buys, each
    at its recorded cash effect (`cash_amount`) or, when the trade moved no cash, at the buy day's
    rate (stored or feed history, nearest earlier day, the current rate when there is none), reduced
    proportionally on sells (average cost method). A position whose quantity no longer matches its
    trade log falls back to average cost price at the current rate. P/L = value now - that basis, so
    holding card, headline and `value-timeline` agree; for a foreign holding it splits into
    `price_effect` (price change at the rate of the purchase) and `currency_effect` (the rate moving
    on the value now). `GET /api/dashboard/portfolio` also returns `invested` = net deposits +
    outside funding (the base-currency cost of buys booked without a cash effect, the same rule as
    the timeline): the basis of the headline total return, so such a buy is not profit. The page
    headline, snapshots and the end of `value-timeline` are holdings plus cash. The timeline values
    each day at that day's rate and close and moves cash only by a trade's recorded `cash_amount`;
    its `cost` is net deposits plus the cost of trades booked without a cash effect.
  - `PUT` and `DELETE /api/dashboard/transactions/{id}/splits`: split a transaction into 2 to 20
    allocations (`category_id`, positive `amount`, `note`) that must add up to its amount (422
    otherwise; regular transactions only). Allocations are stored with the transaction's sign in
    `transaction_splits`. Spending by category, budgets, the spending trend and the monthly review
    count allocations instead of the transaction's own category (`stats.line_*`); totals and balances
    never change. The transaction detail returns `splits`, lists return `split_count`. Setting a
    category on the transaction itself ends its split.
  - `GET /api/dashboard/budgets?month=YYYY-MM` measures budgets over that month (the running period
    without it) and `PATCH /api/dashboard/budgets/{id}` changes name, amount, category (null = all),
    period or end date.
  - `PATCH` and `DELETE /api/dashboard/portfolio/trades/{id}`: edit or delete a trade; positions and
    cash are rebuilt from the trade log, an edit that would oversell is refused with 409.
  - `GET /api/dashboard/stats/spending-by-month?months=N&level=category|parent` and
    `GET /api/dashboard/stats/net-worth?days=N` (`services/stats_trend.py`).
  - `GET /api/dashboard/stats/category-averages?months=3|6|12&kind=expense|income` (also `GET
    /api/agent/category-averages`, MCP tool `category_averages`) and `GET
    /api/dashboard/stats/categories/{id}?months=N` (`services/category_averages.py`). Average per
    category over the last N full calendar months, built on the `stats` helpers, so spending means the
    same as everywhere else. The running month is reported beside the window (`current_month`) and
    never averaged; months before the user's first counted row are left out (`months_counted`, `null`
    in the series). A parent has `own` figures and a rolled-up `total`; a budget counts a category's
    own lines, so its over or under marker compares with `own`. `suggested_budget` is the median
    month rounded up to 5 (under 100), 10 (under 500) or 50. Pages: `/averages` and `/categories/[id]`.
  - `PATCH /api/dashboard/categories/{id}`; `color_index` (0 to 5, the six data hues) on categories
    and on portfolio positions (`PATCH /api/dashboard/portfolio/{position_id}`), assigned to the
    least used index on create (`services/colors.py`).
  - Account security from the session (`api/endpoints/auth.py`): `POST /api/auth/password` changes the
    password (current password, a TOTP code when TOTP is on, new password under the create-user
    policy; every other session ends, this one stays) and `POST /api/auth/recovery-codes` replaces the
    ten recovery codes (password and TOTP code; the new codes are in that answer only). Both re-check
    credentials through `services/auth/login.check_reauth`, the path agent-key creation uses too, so
    wrong answers count toward the per-account and per-IP lockout and a locked account refuses even
    correct answers. Both write audit rows (`auth.password_changed`, `auth.recovery_codes_new`).
  - Move money (`api/endpoints/transfers.py`, `services/transfers.py`): `POST /api/transfers` creates
    two linked `kind = 'transfer'` rows between two of the user's bank or cash accounts in the same
    currency, and `DELETE /api/transfers/{id}` (the outgoing leg's id) removes both. Transfers never
    count as spending or income because only `regular` rows do. `Idempotency-Key` is honoured: its
    sha256 is stored in the legs' `external_ref`, so a repeat returns the existing pair (200), the same
    key with another request is a 409, and an undo frees the key. Audit rows `transfer.create` and
    `transfer.delete`.
- `mail/`: the IMAP mail reader (`imap_client`, `dkim`, `mime`, `config`, `reader`), see `docs/mail-reader.md`.
- `ingest/`: the statement pipeline and the live notification ingest (see below).
- `connectors/`: pure statement parsers (no database, network or clock) behind one contract in
  `base.py`: `valiant_camt053`, `valiant_csv`, `viseca_csv`, `postfinance_csv`, `postfinance_pdf`,
  `generic_csv`, plus the live notification parsers `valiant_mail` and `viseca_notification`
  (text in, `LiveEvent` out). `registry.py` sniffs the connector from file content and hides the ones listed in
  `CONNECTORS_DISABLED`. The broker export importer is a separate pure family:
  `broker_export` (Excel or CSV rows -> `PortfolioEvent`s), `broker_profiles` (header aliases per
  field as data, the Saxo transactions profile, the user's column mapping), `broker_xlsx` (safe
  workbook reading: cached values only, macro-enabled and legacy files refused, size, sheet and
  row caps), `broker_events`, `broker_values`. Instrument ids are mapped to price-feed tickers by
  `services/market/symbols.py`; a commit goes through `services/portfolio/import_events.py`.
- `cli/`: `python -m app.cli`, the operator commands (create, delete and unlock users, reset
  passwords, TOTP, agent keys, optional `demo-data`). Thin wrappers: the logic is in
  `services/auth/admin.py` and `services/auth/agent_keys.py`, so a UI can reuse it. Passwords come
  from a prompt or stdin, never from arguments, and every command writes an audit row with
  `actor_kind = 'cli'`.
- `core/`: settings, async DB session, argon2id password hashing, session, CSRF, TOTP and agent-key helpers, Fernet encryption for stored
  secrets, trusted client-IP resolution for rate limiting.

## Data model

Every table except `quotes` and `daily_closes` is scoped to a user, and deleting the `users` row removes everything
the user owns. Ids are native Postgres `uuid`; money columns are `NUMERIC`. The full column,
constraint and index list is the ORM models in `backend/app/models/` and the Alembic migrations in `backend/alembic/versions/`.

| Table | Purpose |
|---|---|
| `users`, `sessions`, `recovery_codes` | Login, TOTP state, server-side sessions, base currency, public-portfolio token |
| `agent_keys`, `audit_log`, `agent_idempotency` | Scoped API keys (only a sha256 hash is stored), the record of agent, ingest and CLI writes, and the answers kept for an `Idempotency-Key` (hashes only, 24 hours) |
| `accounts`, `balance_observations` | Bank, card, broker and cash accounts; balances reported by sources, used as checks |
| `transactions` | The ledger: pending, booked or void rows with category, merchant and source reference |
| `import_batches`, `notifications`, `card_statements`, `mail_cursors` | Statement uploads, live notification inbox, card bills, mailbox position |
| `categories`, `merchants`, `categorization_rules` | Category tree, merchants and the rules that match them |
| `budgets`, `savings_goals`, `milestones`, `recurring_expenses` | Planning data |
| `stock_positions`, `stock_transactions`, `portfolio_snapshots` | Holdings, trades, value history. The trade log is the source of truth: `services/portfolio/ledger.py` rebuilds a position (weighted-average cost) and the account's CASH position (sum of `cash_amount`) from it. Imported rows carry `source`, `external_ref` (the broker's id plus the kind, else a content hash) and `import_batch_id` |
| `quotes` | Latest market price per symbol (market data, not user-owned) |
| `daily_closes` | One close per symbol and day, with currency and source (`quote`, `feed`, `demo`); market data, not user-owned. The quotes job stores each fresh quote as the day's close; a symbol is backfilled once from the price feed on first use |
| `transaction_splits` | Allocations (category, signed amount, note) of a split transaction; they add up to its amount |
| `symbol_classifications` | Asset type per symbol (auto, user or agent override) |
| `holding_colors` | Data hue (0 to 5) per user and symbol; survives a full sell |
| `watchlist_items` | Tracked tickers |
| `import_profiles` | Saved column mappings for generic CSV import |
| `user_settings` | Per-user key/value settings; sensitive values are encrypted at rest. `portfolio_symbol_map` holds the user's broker-symbol overrides |
| `job_runs` | One row per background job run (for example the mail poll) |

Schema changes go through Alembic (`backend/alembic/versions`, notes in
`backend/MIGRATIONS.md`).

## Statement pipeline (`app/ingest/`)

`ingest_statement_file` turns an uploaded file into ledger rows exactly once.

1. **File identity.** The sha256 of the file (plus the column mapping for a generic CSV) is the
   idempotency key per user. A file whose statements are all imported answers
   `duplicate_file = true` and writes nothing; a file with failed parts is processed again and
   skips the parts already imported.
2. **One statement, one savepoint.** Each statement of a file (a camt.053 file can hold several)
   runs in its own savepoint: route to an account (explicit id, IBAN, card number, label, or the
   single account of that kind; ids are ownership-checked and a new account is only ever created
   for the caller), check currencies, split off lines already in the ledger, match the rest to
   pending rows, write, categorize, reconcile, and only then (if the statement balances) void
   pending rows it does not contain. A failing statement rolls back alone and is recorded as a
   `failed` batch with the reason; the others stand. One commit ends the request.
3. **Locks.** Transaction-level advisory locks serialise imports of the same file and of the same
   account (and the creation of an auto-routed account), so two uploads never race on dedup.
4. **Identity of a line.** A source reference (camt `AcctSvcrRef`, Viseca `TransactionId`) is its
   identity. Lines without one get a hash of account, dates, amount and normalised text plus an
   occurrence number: the n-th identical line of a statement is aligned with the n-th identical key
   already in the ledger, so overlapping statements add nothing and a genuinely new identical
   payment becomes the next occurrence. When a statement provably continues the previous one (its
   opening balance is that closing balance) earlier keys are not reused.
5. **Merging.** A pending row (created from a live notification) that matches a line is upgraded in
   place: same id, notes and user or agent categories kept; booking facts, source, reference and
   batch come from the statement. Ambiguous or amount-changed merges go to the review queue.
6. **Reconciliation.** `accounts.opening_balance` is the balance before the first known booked
   transaction: the earliest statement's opening balance minus every booked row dated before it, kept
   up to date in any import order. Statements with balances are checked internally (opening + lines
   = closing, else rejected), against the previous statement (`gap`) and against the ledger
   (`mismatch`). `balanced` also needs an independent anchor (another statement); a lone statement
   is `unverified`. Only a `balanced` statement may void pending rows (an edited one is voided
   too, flagged, and restorable); `accounts.reconciled_through` is the end of the balanced chain.
7. **Other sources.** The same payment exported by camt.053 and a CSV of one account is recognised
   (same booking date, value date, amount, similar text; the other source's reference is kept in
   `source_refs`); uncertain cases insert and flag both rows `possible_duplicate`.
8. **After the import.** A classifier training marker is written (consumed by the
   `classifier_train_queued` job); nothing trains inside the request. The optional AI step runs
   after the commit, in its own short transaction, never fails the import, and can only write to
   the caller's own rows and categories. Deleting a transaction voids it (`deleted_by_user`) so a
   re-import does not bring it back; the review queue can restore it, and can swap an ambiguous
   merge using the per-row `merge_log`.

9. **Card bills** (`ingest/settle.py`, a post-apply hook). A booked debit on a bank account that is
   the `settlement_account_id` of a card, and that matches the card's `settlement_match` (IBANs,
   patterns; connector defaults when empty), becomes a `settlement` row linked to a
   `card_statements` row. Until the card CSV brings the real payment credit, a derived credit
   (`source = derived`, `pending`) is booked on the card so owed drops on the payment date; the
   real row replaces it in place (no double credit), in either import order. The bill must equal
   the exact sum of the oldest uncovered card rows (a prefix); otherwise it is `mismatch`, nothing
   is assigned or adjusted, and the review queue shows the difference and the likely cause. Both
   accounts of a link are locked up front by the pipeline (`settle.lock_with_linked`). Both legs are
   `settlement` rows: never spending, never income.

Balances are computed, never stored: booked = opening balance + booked rows, available = booked +
pending rows, card owed = minus the available balance (`owed_pending` is the part from pending purchases).
Statistics count only `regular`, non-`void` rows (pending rows count on their event date); money
coming back to a card account (a refund) reduces spending in its category instead of counting as
income. Budgets, cash flow and recurring detection use the same rule.

## Live notification ingest (`ingest/live.py`)

A bank notification (mail text) or a card push forwarded from the phone becomes a `pending` ledger
row within minutes; the statement import later upgrades it in place (see "Merging" above). The
phone posts to `POST /api/ingest/notifications` with an `ingest` key bound to one source; the
payload contract and the forwarder setup are in [notification-ingest.md](notification-ingest.md).

1. **Idempotency.** `(user, source, external_id)` is unique; the id is the forwarder's event id, the
   mail `Message-ID`, or a hash of the content. An advisory lock per id serialises overlapping
   retries; a known notification returns its first outcome and changes nothing.
2. **Every request is recorded** in `notifications` with a status: `pending_created`, `matched`
   (the statement upgraded its row), `linked_booked`, `duplicate`, `unparsed`, `unrouted`,
   `ignored`. The raw text is stored encrypted and cleared by the raw purge job.
3. **Routing** (`live_routing.py`): card digits, then the account label, then the single account of
   the connector's institution and kind. Anything ambiguous or unknown is `unrouted` (review queue:
   assign an account or dismiss). A foreign currency is not converted: it is `unrouted` too.
4. **Booking** under the account's advisory lock (the one statement imports hold): link to a booked
   row of the same payment that no notification owns yet, else link to the row another channel
   (push and mail) made for it within 30 minutes, else create the pending row with the connector's
   time to live and run the rule chain (no AI inline).
5. **Balances.** A balance in a notification is stored as a `balance_observations` row and compared
   with the ledger; it never changes the ledger. A difference shows in the review queue.
6. **Unparsed text** stays encrypted for review; `POST /api/review/notifications/reparse` runs the
   parsers again after a pattern was added (a notification becomes a row once). Declined card
   payments are `ignored` and create nothing.

## Categorization

Explicit rules, merchant table, keywords, past transactions, the per-user classifier, and only
then (optionally) the LLM. Each result records its source in `transactions.category_source`; a
category set by a user or an agent is never overwritten by an import, and manual corrections feed
the merchant rules and classifier.

## Frontend

Routes: `/` (widget dashboard), `/accounts`, `/portfolio`, `/transactions`, `/review` (the review queue),
`/stats`, `/averages` (usual spending per category), `/budgets`, `/goals`, `/categories` and
`/categories/[id]`, `/merchants`, `/names` (the names check: one row per shop, so a merchant name can be
fixed once for all its lines), `/trips` (runs of foreign-currency card payments confirmed as a trip and kept out
of the everyday averages unless the trip is set to count), `/settings`, `/move` (move money between own
accounts), `/import`, `/share` and `/share-target` (the PWA share target: the service worker parks a shared
statement in Cache Storage and `/import?shared=1` picks it up), `/login`, and `/p/[token]` for the public portfolio
view. Loan scenarios ("can I afford it?") are served under `/api/dashboard/loans`. Server state goes through TanStack Query hooks in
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
Mail, AI and agent credentials are always encrypted with `TOKEN_ENCRYPTION_KEY` (there is no plaintext
mode) and the settings API only ever returns the constant mask `********` for them. Production is the
default environment and refuses to start without an encryption key, https `APP_ORIGINS` and secure
cookies; interactive docs and `/openapi.json` exist only in development, `/api/docs/agent*` needs an
agent key or a session, and the public share routes are rate limited and bounded.

## Agent API

`api/endpoints/agent/` has one thin router per area (summary, transactions, categories, rules, review,
accounts, cards, imports, planning, portfolio, meta). A router parses the request, names its scope with
`agent_read` or `agent_write` (`api/deps/agent.py`, never the HTTP method), calls one service and shapes
the answer; `tests/architecture/test_layering.py` fails when it touches the database. Only
`/api/agent/*`, `/api/ingest/notifications` (ingest keys) and the read-only `/api/docs/agent*` accept a
key: every dashboard route is session only, so a key cannot reach settings, key management, login,
card settlement setup, accepting a statement difference, or job control
(`tests/api/agent/test_scopes.py` enumerates all routes).

- Writes live in `services/agent/` (`transactions`, `rule_ops`, `review_ops`, `ops`) and do not commit:
  `services/agent/idempotency.run_once` commits the change, its audit rows and the stored answer in one
  transaction and undoes all of it when anything fails. The audit row holds the agent key, the entity and
  the before and after of the changed fields (amounts and merchant names belong there, never in a log).
- Budgets (`services/agent/budgets.py`) are a preview and an apply over the dashboard's own `Budget` rows
  (name, optional category, amount per period, start and end date; there are no per-month amounts). Both
  need a write key. A line is `set` (amount; creates the budget when none matches) or `delete` and names
  its budget by id, category id, category name or `overall`; at most 60 lines, amounts 0 to 1,000,000.
  `preview` resolves every line against the user's own rows and writes nothing. Its `diff_hash` is a
  sha256 over the user id and every resolved line including the amounts it starts from. `apply` locks the
  user's budget rows, recomputes the diff and refuses (409) unless the hash is identical, so it writes
  exactly what was shown and a budget that changed in between makes the preview stale. Line errors (unknown,
  ambiguous or repeated targets) refuse the whole call (422). One audit row per change (action
  `budget.create|update|delete`), one `undo_token` for the call; undo removes created budgets, puts changed
  fields back and recreates deleted ones, each only while the budget is still as the change left it.
- A category or notes a user set stay unless the call passes `override_user=true`; bulk calls take at most
  100 ids and are all or nothing; deleting a transaction is the soft delete (restorable from the review
  queue); lists are paged (at most 200) in a stable order; each key has a read and a write rate bucket.
- `services/review_reports.py` builds `monthly_review` (totals, categories against last year and the
  trailing average, unusual transactions by a documented rule, subscriptions, card owed and bill checks,
  silent live feeds, data quality) and `statement_reminders` (setting `statement_reminder_day`, default 5).
- `services/docs_service.py` generates `GET /api/agent/docs` from the live routes plus a short hand-written
  semantics section (sign convention, pending/booked/void, estimated amounts, settlements are not spending,
  how review items are resolved).

## Background jobs

One in-process runner (`backend/app/jobs/runner.py`) starts with the API when `JOBS_ENABLED=true`.
It holds a Postgres advisory lock, so a second process waits instead of double-running. Jobs
(`portfolio_snapshot`, `quotes_refresh`, `classifier_train`, `classifier_train_queued`,
`session_cleanup`, `raw_purge`, `backup_check`) each run in their own session with a timeout and a
`job_runs` row that never holds amounts, names, mail text or secrets. A run missed while the app was
down happens once. `python -m app.cli run-job <name>` runs one job now. `/health` is liveness only;
`/health/ready` reports ok or fail for database, migrations, runner heartbeat and backup freshness
(a setup without the backup profile reports ok: "not configured" is not a failure).

## Known limitations and planned work

Known limitations:

- Month tile, statistics and net worth add amounts of different currencies as stored. A user with accounts
  in several currencies needs conversion at each row's date; this is not built.
- The outbound URL guard resolves DNS once per request and checks every address it got before connecting;
  pinning the resolved address would need every caller changed.
- The login lockout reads its last failure from the audit log, so pruning the audit log would change
  lockout behaviour.
- Statement reminders skip accounts without an institution (generic CSV accounts).

Planned (not built, in no particular order):

- Export of transactions and a full data export (only imports exist today).
- A first-run checklist and a per-bank guide on where to download statements.
- Notifications (bill due, budget threshold, missing statement) without amounts in the payload.
- Foreign-currency conversion in the statistics and net worth.
- A prebuilt container image, so installing does not need a local build.
