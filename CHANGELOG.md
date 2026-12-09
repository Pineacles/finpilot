# Changelog

Grouped from the commit history; dates are commit dates. There are no tagged releases yet, so
everything below is "unreleased" and sits on the `revival` branch.

## 2026-12-01 to 2026-12-09

- Subscriptions screen: recurring charges with monthly and yearly cost, next expected date, price changes and
  confirm, ignore or cancelled decisions (migration 0008).
- Cash-flow projection: 30, 60 and 90 day balance per account and in total from recurring income,
  subscriptions and budgets, with the assumptions listed.
- Swiss QR-bill: read from an image, PDF or pasted text, validated (SPC header, IBAN and QR-IBAN checksums,
  QR and creditor references), saved as a bill to pay with a due date (migration 0009).
- First-run guide on the Overview for users without accounts: add an account, bring in transactions, set a
  budget; skippable. New `POST /api/dashboard/accounts`.
- First-run guide on the Overview for users without accounts: add an account, bring in transactions, set a
  budget; skippable. New `POST /api/dashboard/accounts`.
- Weekly recap card on the Overview: last week against the week before and the budget, top categories,
  unusual payments and what is due in the next seven days.
- Average spending per category, a page per category, and the matching agent route and MCP tool.
- Agent API and MCP adviser tools: recurring payments, goals, loan scenarios, portfolio depth, net worth
  history, money signals, budget preview and apply with a diff hash, category creation.
- Strict categorization rules: payment channels never match, preview and apply on old rows, rule
  suggestions, fail-closed pattern checks, `RULE_MAX_COUNTERPARTIES`.
- Trips (foreign-currency runs kept out of everyday figures) and the names check.
- Loan scenarios, cash reserve card, pension account values, budget planning from averages.
- Viseca card bill PDF connector (accepted only when it reconciles to the cent), multi-file import,
  Saxo workbook trades, own investment accounts.
- Net worth in the base currency with cash, portfolio snapshots backfilled from the trade log.
- Frontend: cobalt glass design, loading shapes, prefetching, optimistic writes, keyboard shortcuts on
  the activity list, 44 px touch targets, server-side paging, filtering and search of transactions.
- Classifier and rules fixes (money going out is never income, card issuer categories, trusted history).

## 2026-11-11 to 2026-11-12

- Backend rebuilt around a squashed baseline migration, new schema with native uuid and NUMERIC money.
- Server-side sessions, argon2id, optional TOTP, login lockout, scoped agent keys stored hashed.
- Statement pipeline with reconciliation, credit card settlement logic, live notification ingest.
- Portfolio and market services split, stored quotes and daily closes, broker export import.
- Hardened Docker images and compose file, encrypted backup service, `check-config`, fresh-install
  smoke test, CI with audits.
- MCP server for the agent API; PWA frontend with overview, activity, review and settings screens.

## 2026-04-06 to 2026-07-12 (first version)

- Finance dashboard with CSV and camt.053 import, categorization (rules, merchants, ML classifier,
  fuzzy matching), statistics, budgets, goals, portfolio with live quotes, mail reader.
- CI with ruff, pytest and eslint gates.
