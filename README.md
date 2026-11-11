# FinPilot

A personal finance app I built around Swiss e-banking: import bank and card
statements, categorize them automatically, track a small ETF/stock portfolio,
and expose a narrow API for a personal AI agent.

[![CI](https://github.com/Pineacles/finpilot/actions/workflows/ci.yml/badge.svg)](https://github.com/Pineacles/finpilot/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

![Dashboard overview](docs/screenshots/dashboard.png)

The screenshots use a deterministic, fully synthetic demo dataset (`python -m app.cli demo-data`, see below).

## What it does

- **Statement import**: camt.053 XML (ISO 20022), Valiant and Viseca CSV, PostFinance PDF
  statements, and a generic column mapper with saved import profiles. Imports are deduplicated
  by bank reference, with a fuzzy fallback.
- **Categorization that learns**: keyword rules, then a merchant table, then transaction
  history, then a per-user scikit-learn classifier (TF-IDF + SGD). An LLM is used only for
  genuinely unknown merchants. It is a per-user setting: Anthropic, any OpenAI-compatible
  endpoint, or a custom gateway, optionally enriched by a SearXNG lookup. User-supplied URLs go
  through an SSRF guard.
- **Credit card settlement**: detects the monthly card-bill payment on the bank account and
  zeroes the card balance, idempotently, so re-importing a statement is a no-op.
- **Portfolio**: positions and trades with live Yahoo Finance quotes, staleness and FX warnings,
  asset-type classification (equity, ETF, index, ...), value timeline and price charts, and an
  optional public read-only share link.
- **Gmail poller**: reads bank notification emails over IMAP and records the transactions.
- **Planning**: monthly and yearly statistics, budgets, savings goals with milestones, recurring
  payment detection with an upcoming-payments view, and a watchlist.
- **Customizable dashboard**: widget registry with per-user visibility and order.
- **Agent API**: `X-API-Key` authenticated routes under `/api/agent/*` over the same service
  layer as the UI (summaries, transactions, categorization, budgets, goals, merchants, trades,
  watchlist), plus self-describing docs at `/api/docs/agent`.

## Stack

| Layer | Technology |
|---|---|
| Frontend | Next.js 16 (App Router), React 19, TypeScript, Tailwind CSS 4, TanStack Query, Recharts |
| Backend | FastAPI, Python 3.12, async SQLAlchemy 2, Alembic, slowapi rate limiting |
| Database | PostgreSQL 16 (SQLite in tests) |
| Auth | server-side sessions in an HttpOnly cookie for the UI (argon2id, optional TOTP), scoped per-user API keys for the agent API |
| ML | scikit-learn, thefuzz |
| External | Yahoo Finance, Anthropic / OpenAI-compatible LLM, Gmail IMAP |
| Infra | Docker Compose, GitHub Actions (pytest, tsc, eslint, build) |

Login lockout: five failed password or TOTP attempts lock new logins for that account for 15 minutes (the lock never grows; failures are forgotten after 24 hours; signed-in sessions are unaffected). To end a lock at once run `python -m app.cli unlock-user --email you@example.com` (the CLI ships with the user lifecycle package).

Privacy: AI categorization sends merchant names, amounts and descriptions to the AI endpoint you configure, and Yahoo Finance receives the tickers you hold.

Architecture, data model and integrations are described in [docs/architecture.md](docs/architecture.md).

## Run it locally

```bash
cp .env.example .env        # set POSTGRES_PASSWORD, TOKEN_ENCRYPTION_KEY, APP_ORIGINS (see below)
docker compose up -d        # web on :3010, api on :8001
# create your user: the password is prompted for (twice), never passed as an argument
docker compose exec api python -m app.cli create-user --email you@example.com --display-name "Your Name"
# non-interactive: docker compose exec -T api python -m app.cli create-user ... --password-stdin < password.txt
```

Passwords need 12 to 1024 characters. Other operator commands (run `python -m app.cli --help`):
`delete-user`, `reset-password`, `unlock-user`, `list-users`, `enable-totp`, `disable-totp`,
`new-recovery-codes`, `create-agent-key` (the key is printed once; scopes `read`, `write`, `ingest`,
and `--ingest-source` for ingest keys), `list-agent-keys`, `revoke-agent-key`.

To look around with invented data, add it to a fresh user (it refuses a user that already has
transactions unless `--force`; never use it on a real account):

```bash
docker compose exec api python -m app.cli demo-data --email you@example.com
```

## Configuration

All settings live in `.env` (documented in [.env.example](.env.example)). The defaults are
production values: with `ENVIRONMENT=production` (the default) the API refuses to start unless
`TOKEN_ENCRYPTION_KEY` is a valid Fernet key, `APP_ORIGINS` lists https origins and
`COOKIE_SECURE` is true, and it serves no `/docs`, `/redoc` or `/openapi.json`. To try it on
`http://localhost` set `ENVIRONMENT=development`, `COOKIE_SECURE=false` and
`APP_ORIGINS=http://localhost:3010` (never on a public host). Enable `TRUST_PROXY_HEADERS` only
when a trusted reverse proxy is the only path to the app and the ports are bound to loopback.
Rate limits are kept in memory, so the API must run with one uvicorn worker.

Tests run offline: `cd backend && pytest tests -q`, and `cd frontend && npx tsc --noEmit`.

## License

[MIT](LICENSE)
