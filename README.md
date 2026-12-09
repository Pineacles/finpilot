# FinPilot

FinPilot is a self-hosted personal finance app for one household: upload bank and card statements,
get them categorised, and see spending, budgets, cards and a small investment portfolio in one place.
It is built around Swiss e-banking (camt.053, Valiant, Viseca, PostFinance) but the generic CSV
importer, configurable currency and time zone make it usable elsewhere.

[![CI](https://github.com/Pineacles/finpilot/actions/workflows/ci.yml/badge.svg)](https://github.com/Pineacles/finpilot/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

**Who it is for:** people who want their finances on their own machine, fed by statement files and
bill uploads (no bank API logins), for one household with a few users. It is not a hosted service.

Screenshots: none are published at the moment (the earlier ones showed an outdated design). To see
the app with invented data, follow the quick start and run the `demo-data` command described below.

## What it does

- **Statement import**: camt.053 XML (ISO 20022), Valiant and Viseca CSV, PostFinance PDF
  statements, and a generic column mapper with saved import profiles. A file is imported once
  (same file twice does nothing), overlapping statements add no duplicates, and statements with
  balances are reconciled against the ledger.
- **Categorization that learns**: keyword rules, then a merchant table, then transaction
  history, then a per-user scikit-learn classifier (TF-IDF + SGD). An LLM is used only for
  genuinely unknown merchants. It is a per-user setting: Anthropic, any OpenAI-compatible
  endpoint, or a custom gateway, optionally enriched by a SearXNG lookup. User-supplied URLs go
  through an SSRF guard.
- **Credit card settlement**: card purchases count as spending on the day of purchase, in their own
  category. The monthly bill debited from the bank is recognised (by the card's settlement account
  and patterns), kept as a settlement transfer that never counts as spending, and checked against the
  purchases it covers; a difference goes to the review queue. The app shows what is currently owed
  on each card.
- **Portfolio**: positions and trades with live Yahoo Finance quotes, staleness and FX warnings,
  asset-type classification (equity, ETF, index, ...), value timeline (each date at that date's
  exchange rate) and price charts, and an optional public read-only share link. Holdings are
  entered by hand or imported from a broker's transaction export (Excel or CSV): a built-in
  profile for the Saxo transactions export, or a column mapping for any other broker. Imports are
  previewed first, idempotent (the broker's transaction id is the key) and undoable per batch.
  Edits and deletes of trades recompute positions and cash from the trade log.
- **Mail reader**: reads bank and card notification mails over IMAP (any provider) and records the payments; see `docs/mail-reader.md`.
- **Planning**: monthly and yearly statistics, budgets, savings goals with milestones, recurring
  payment detection with an upcoming-payments view, a subscriptions screen (monthly and yearly cost,
  price changes, confirm, ignore or mark cancelled; see `docs/subscriptions.md`), a 30, 60 and 90 day cash-flow projection per account
  (`docs/cashflow-forecast.md`), Swiss QR-bill reading from a photo, PDF or pasted text with
  full Swiss Payment Standards checks, kept as bills to pay (`docs/qr-bill.md`), a weekly recap card on the Overview (`docs/weekly-recap.md`), a skippable first-run guide (`docs/onboarding.md`), and a watchlist.
- **Everyday tools**: averages per category (usual spending over 3, 6 or 12 months), trips (runs of
  foreign-currency payments kept out of everyday figures), a names check to fix a merchant name once
  for all its lines, move money between your own accounts, loan and purchase scenarios, a review queue
  for anything uncertain, and a phone-friendly PWA with a share target for statement files.
- **Customizable dashboard**: widget registry with per-user visibility and order.
- **Agent API**: `X-API-Key` authenticated routes under `/api/agent/*` over the same service
  layer as the UI: a financial summary, a monthly review (every number reproducible from the
  transactions behind it), statement reminders, transactions, categorization with rules, the review
  queue, card bills, planning reads, the portfolio and the watchlist, statement and broker imports.
  `read` keys read, `write` keys also change things (audited, all or nothing, soft deletes, optional
  `Idempotency-Key`, per-key rate limits). Budgets are written in two steps: `POST /api/agent/budgets/preview`
  returns the server-computed diff (per line before and after, monthly totals, errors) and a `diff_hash`;
  `POST /api/agent/budgets/apply` writes exactly that diff only when the hash still matches, with one audit
  row per change and an `undo_token` for `POST /api/agent/undo`. `GET /api/agent/docs` is the machine-readable reference;
  the same text is at `/api/docs/agent`.

## Stack

| Layer | Technology |
|---|---|
| Frontend | Next.js 16 (App Router), React 19, TypeScript, Tailwind CSS 4, TanStack Query, Recharts |
| Backend | FastAPI, Python 3.12, async SQLAlchemy 2, Alembic, slowapi rate limiting |
| Database | PostgreSQL 17 |
| Auth | server-side sessions in an HttpOnly cookie for the UI (argon2id, optional TOTP), scoped per-user API keys for the agent API |
| ML | scikit-learn, thefuzz |
| External | Yahoo Finance, Anthropic / OpenAI-compatible LLM, your mail provider's IMAP |
| Infra | Docker Compose, GitHub Actions (ruff, mypy, pytest, tsc, eslint, build, audits, smoke test) |

Login lockout: five failed password or TOTP attempts lock new logins for that account for 15 minutes (the lock never grows; failures are forgotten after 24 hours; signed-in sessions are unaffected). To end a lock at once run `python -m app.cli unlock-user --email you@example.com` (the CLI ships with the user lifecycle package).

Privacy: AI categorization sends merchant names, amounts and descriptions to the AI endpoint you configure, and Yahoo Finance receives the tickers you hold.
Deleting a user (`python -m app.cli delete-user`) removes everything they own and blanks the
before/after payloads of their audit rows; one row naming the address and the delete event remains.
Data that was deleted still lives on in the encrypted database backups until those backups age out
(see the backup retention in `backup/README.md`); restoring an old backup brings it back.

Architecture, data model and integrations are described in [docs/architecture.md](docs/architecture.md).

## Install

Requirements: Docker Engine with Compose v2, `git`, and `python3` (standard library only, used to
generate secrets). About 2 GB of free RAM. For anything beyond trying it on one computer you also
need a domain with HTTPS in front of it (see [Behind a reverse proxy](#behind-a-reverse-proxy-or-tunnel)).

```bash
git clone https://github.com/Pineacles/finpilot.git && cd finpilot

# 1. Configuration: creates .env with fresh random secrets. APP_ORIGINS is the address you will
#    open in the browser (https, no path).
./scripts/init-env.sh --origin https://finpilot.example.com
#    To try it on this computer over plain http instead (never on a public host):
#    ./scripts/init-env.sh --origin http://localhost:3010 --set ENVIRONMENT=development --set COOKIE_SECURE=false

# 2. Build, validate the configuration, start.
docker compose build
docker compose run --rm --no-deps api python -m app.cli check-config
docker compose up -d

# 3. Create the first user (prompts for the password twice; 12 to 1024 characters).
docker compose exec api python -m app.cli create-user --email you@example.com --display-name "Your Name"
```

Open the web port (`http://127.0.0.1:3010` by default; published on loopback only) and sign in.
`docker compose ps` shows all three services `healthy`. `.env` is created with mode 600; back up
`TOKEN_ENCRYPTION_KEY` from it (stored mail, AI and agent credentials cannot be decrypted without
it). `check-config` prints every problem with its variable name and exits non-zero, so it is safe to
run again after editing `.env`.

Useful operator commands (`python -m app.cli --help` lists all): `create-user --password-stdin`
(non-interactive: `printf '%s\n' "$PASSWORD" | docker compose exec -T api python -m app.cli
create-user ... --password-stdin`), `reset-password`, `unlock-user`, `list-users`,
`create-agent-key`, `revoke-agent-key`, and `demo-data` to look around with invented data (refuses a
user that already has transactions; never use it on a real account). `backfill-instrument-types --email you@example.com`
re-reads stored Saxo imports (or `--file export.xlsx`) to sort holdings into ETFs and stocks, and
`rebalance-category-colors --email you@example.com` gives the six most-spent categories six
different colours (both take `--dry-run`).

### Two-factor login (TOTP)

```bash
docker compose exec api python -m app.cli enable-totp --email you@example.com
```

It prints an authenticator URI and secret, asks for the current 6-digit code and then prints one-time
recovery codes: store them, they are shown once. From then on sign-in asks for a code.
`disable-totp` and `new-recovery-codes` are the matching commands.

### Backups

```bash
age-keygen -o finpilot-backup.key          # on your own computer; keep the key file OFF the server
# put the public key in .env:  BACKUP_AGE_RECIPIENT=age1...
docker compose --profile backup up -d      # daily encrypted dump, 14 daily / 8 weekly / 12 monthly
```

The server holds only the public key. [backup/README.md](backup/README.md) has the settings and the
restore procedure; test a restore once before you rely on it.

### Upgrading

```bash
git pull
docker compose build
docker compose up -d          # database migrations run automatically when the api starts
```

Take a backup first. A rollback is restoring the backup on the previous version.

**Database roles.** The api and the backup service no longer connect as the Postgres superuser:
`db/init/10-roles.sh` creates `APP_DB_USER` (owns the application database, not a superuser) and
`BACKUP_DB_USER` (read-only) the first time the database starts. For an install created before this
change, add `APP_DB_PASSWORD` and `BACKUP_DB_PASSWORD` (random, letters, digits, `-` and `_`) to
`.env`, then run once:

```bash
docker compose up -d db        # recreates db so it sees the new variables
docker compose exec db sh /docker-entrypoint-initdb.d/10-roles.sh
docker compose up -d           # api now connects as the application role
```

The script is idempotent and hands the existing tables to the application role. The web container is
on a separate network and cannot reach the database at all.

### Behind a reverse proxy or tunnel

The containers publish on `BIND_HOST` (default `127.0.0.1`). Point your proxy or tunnel at the **web**
port only (`127.0.0.1:3010`), never at the API port, and let the proxy terminate TLS.

- `APP_ORIGINS` must be exactly the origin browsers use (`https://finpilot.example.com`). Writes
  from any other origin get 403.
- **Set `TRUST_PROXY_HEADERS=true` and `HSTS_ENABLED=true` behind a reverse proxy or tunnel.** Both
  default to `false` because they are only correct in that setup: with `TRUST_PROXY_HEADERS=false`
  every visitor looks like the proxy's address, so rate limits and the login lockout see one single
  client; with it `true` and no proxy in front, a client could pick its own address. Likewise HSTS
  must not be sent until the site really works over HTTPS. `python -m app.cli check-config` warns when
  `APP_ORIGINS` is https and `TRUST_PROXY_HEADERS` is false.
- With `TRUST_PROXY_HEADERS=true` the web container takes the client address from
  `CF-Connecting-IP` / `X-Forwarded-For` only when the connection reaches it from a loopback or
  private address (the tunnel or a local proxy), and sets (never appends to) the headers it passes on to
  the API; a client-supplied value from anywhere else is discarded. The API again honours them only
  from an internal peer. Keep `BIND_HOST` at `127.0.0.1` and make the proxy overwrite those headers.
- `HSTS_ENABLED=true` adds `Strict-Transport-Security` once the site really works over HTTPS.
- Do not publish the ports on `0.0.0.0` instead of using a proxy.
- **The agent API is not reachable through the web port.** The web container answers 404 to any request
  that carries an `X-API-Key` header, except under `/api/ingest/` (the phone notification forwarder).
  AI assistants call the agent API (`/api/agent/*`) on its own loopback port,
  `http://127.0.0.1:${API_PORT}`, from the same machine (or over an SSH tunnel), never through the
  public URL.
- Request bodies are limited before authentication: 64 KB for JSON and form routes, 8 KB for the
  notification endpoint, and 20 MB (statements) or 10 MB (broker files) only on the upload routes.

Rate limits are kept in memory, so the API runs exactly one worker (the image enforces this).

### Verifying an install

`bash scripts/smoke.sh` is the proof that the steps above work: from a generated `.env` it builds the
images, starts a separate compose project on loopback ports 18120 and 13120, signs in through the web
port, imports a synthetic statement, checks headers, CSP, 404s for `/docs`, request size limits, that the
agent API is not served through the web port, the database roles and networks, the client-address
chain, session end, and a backup restore, then removes everything it created. It touches nothing outside its own project.

## Development

```bash
# backend (Python 3.12, uv)
docker compose -f docker-compose.test.yml up -d       # throwaway Postgres on 127.0.0.1:55432
export TEST_DATABASE_URL=postgresql+asyncpg://finpilot_test:finpilot_test@127.0.0.1:55432/finpilot_test
cd backend && uv sync --frozen
uv run ruff check . && uv run ruff format --check . && uv run mypy app && uv run pytest tests -q

# frontend (Node 22)
cd frontend && npm ci && npx tsc --noEmit && npx eslint src && npm run build
```

To run the API outside Docker set `ENVIRONMENT=development`, `COOKIE_SECURE=false`,
`APP_ORIGINS=http://localhost:3010` and a `DATABASE_URL` in `backend/.env`, run
`uv run alembic upgrade head` and `uv run uvicorn app.main:app --port 8001`, then `npm run dev` in
`frontend` (it proxies `/api` to `http://localhost:8001`, see `API_URL`). Development also serves
`/docs`. Settings are documented in [.env.example](.env.example). With `ENVIRONMENT=production` (the
default) the API refuses to start unless `TOKEN_ENCRYPTION_KEY` is a valid Fernet key, `APP_ORIGINS`
lists https origins, `COOKIE_SECURE` is true and the database password is not a placeholder, and it
serves no `/docs`, `/redoc` or `/openapi.json`.

## MCP adviser

`mcp/` holds a small MCP server (one Python file, standard library only) that lets an AI assistant
read your finances and make careful, undoable changes through the agent API. Reads use a read key;
changes need a separate write key and an explicit confirmation gate controlled by the host program.
Setup and the tool list are in [mcp/README.md](mcp/README.md). It is optional.

## Security model

- Single-household trust: every user's data is scoped to that user; sessions are HttpOnly cookies
  (argon2id passwords, optional TOTP, login lockout); writes check the request origin.
- API keys for assistants are scoped (`read` or `write`), encrypted at rest, audited, and rejected on
  every dashboard route. The agent API is not served through the public web port.
- Secrets in `.env` are generated by `scripts/init-env.sh`; the containers run read-only,
  unprivileged, with the database on a network the web container cannot reach.
- Report vulnerabilities privately, see [SECURITY.md](SECURITY.md).

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) and the [Code of Conduct](CODE_OF_CONDUCT.md). Changes are
listed in [CHANGELOG.md](CHANGELOG.md).

## License

[MIT](LICENSE)
