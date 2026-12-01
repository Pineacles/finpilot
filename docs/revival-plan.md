# FinPilot revival plan

Status: design, not yet implemented. Baseline: `master` at `c045f47`.

This plan covers the rebuild of the backend into a trustworthy ledger fed by
statements and live notifications, a redesigned auth layer, and the tooling
to keep the public repo installable by anyone. The current Next.js frontend
is kept alive with the smallest changes the new auth needs; a phone-first PWA
replaces it in a later phase and is out of scope here.

Conventions used below:

- "Owner config" means gitignored files (`.env`, `docker-compose.override.yml`).
  Nothing owner-specific goes into tracked files.
- Paths are relative to the repo root.
- `NUMERIC(14,2)` is called `money`, `NUMERIC(20,8)` is called `qty`,
  `NUMERIC(18,6)` is called `price`, `NUMERIC(18,8)` is called `rate`.
- Every `id` is a native Postgres `uuid` generated app-side (`uuid.uuid4()`).
- Every timestamp is `timestamptz`; `created_at` has `server_default now()`.
- Enumerations are `varchar` plus a `CHECK` constraint, not Postgres `ENUM`
  types (cheaper to extend in later migrations).
- "User-owned FK" means a FK to `users.id`, always `ON DELETE CASCADE`.

---

## A. Target domain model

The squashed baseline (`backend/alembic/versions/0001_baseline.py`) creates
exactly these tables. Existing table and class names are kept where the
meaning does not change, to limit churn in code that is not rewritten.

### A.1 Identity and access

#### `users`

| column | type | notes |
|---|---|---|
| id | uuid PK | |
| email | varchar(255) not null | stored lowercased; `CHECK (email = lower(email))` |
| password_hash | varchar(255) not null | argon2id PHC string |
| display_name | varchar(100) not null | |
| base_currency | char(3) not null | default from `DEFAULT_CURRENCY` (CHF in `.env.example`) |
| timezone | varchar(64) not null | default from `APP_TIMEZONE` (Europe/Zurich) |
| token_version | integer not null default 0 | bumped on password reset, TOTP change, "sign out everywhere" |
| totp_secret_enc | text null | Fernet-encrypted base32 secret |
| totp_enabled_at | timestamptz null | TOTP enforced when not null |
| totp_last_step | bigint null | last accepted 30 s step, blocks code replay |
| failed_login_count | integer not null default 0 | password and TOTP failures |
| locked_until | timestamptz null | |
| last_login_at | timestamptz null | |
| public_share_token | varchar(64) null | unique |
| public_portfolio | boolean not null default false | |
| created_at, updated_at | timestamptz | |

Indexes: `uq_users_email (email)`, `uq_users_public_share_token (public_share_token)`.
The old `users.api_key` column is gone (replaced by `agent_keys`).

#### `sessions`

| column | type | notes |
|---|---|---|
| id | uuid PK | internal id, shown in "signed-in devices" |
| user_id | uuid FK users CASCADE | |
| token_hash | char(64) not null | sha256 hex of the 256-bit cookie token |
| state | varchar(16) not null | `mfa_pending` \| `active` |
| token_version | integer not null | copy of `users.token_version` at creation |
| created_at | timestamptz | |
| last_seen_at | timestamptz not null | updated at most every 5 minutes |
| idle_expires_at | timestamptz not null | last_seen + `SESSION_IDLE_DAYS` (7) |
| expires_at | timestamptz not null | created + `SESSION_TTL_DAYS` (30); `mfa_pending`: +5 min |
| user_agent | varchar(255) null | truncated |
| ip | varchar(45) null | client IP as resolved by `core/client_ip.py` |

Indexes: `uq_sessions_token_hash`, `ix_sessions_user_id`, `ix_sessions_expires_at`.

#### `recovery_codes`

| column | type | notes |
|---|---|---|
| id | uuid PK | |
| user_id | uuid FK users CASCADE | |
| code_hash | char(64) not null | sha256 hex; codes are 80-bit random, so no slow hash needed |
| used_at | timestamptz null | single use |
| created_at | timestamptz | |

Indexes: `uq_recovery_codes_user_hash (user_id, code_hash)`.

#### `agent_keys`

| column | type | notes |
|---|---|---|
| id | uuid PK | |
| user_id | uuid FK users CASCADE | |
| name | varchar(100) not null | "assistant", "phone forwarder" |
| prefix | varchar(16) not null | first chars of the key, for display and logs |
| key_hash | char(64) not null | sha256 hex of the full key |
| scope | varchar(8) not null | `CHECK (scope IN ('read','write','ingest'))` |
| ingest_source | varchar(32) null | required when scope = ingest, e.g. `viseca_push`; `CHECK ((scope = 'ingest') = (ingest_source IS NOT NULL))` |
| expires_at | timestamptz null | |
| last_used_at | timestamptz null | updated at most once a minute |
| last_used_ip | varchar(45) null | |
| revoked_at | timestamptz null | |
| created_at | timestamptz | |

Indexes: `uq_agent_keys_key_hash`, `ix_agent_keys_user_id`.
Key format: `fp_<scope letter>_<43 chars base64url of 32 random bytes>` (for
example `fp_w_...`). Shown once at creation.

#### `audit_log`

| column | type | notes |
|---|---|---|
| id | bigint identity PK | |
| user_id | uuid FK users CASCADE | |
| actor_kind | varchar(8) not null | `user` \| `agent` \| `ingest` \| `cli` \| `system` |
| agent_key_id | uuid FK agent_keys SET NULL | |
| action | varchar(64) not null | dotted, e.g. `transaction.update`, `auth.login_failed`, `agent_key.create` |
| entity_type | varchar(32) null | |
| entity_id | uuid null | |
| before | jsonb null | changed fields only |
| after | jsonb null | changed fields only |
| request_id | varchar(36) null | |
| created_at | timestamptz | |

Indexes: `ix_audit_log_user_created (user_id, created_at DESC)`,
`ix_audit_log_entity (entity_type, entity_id)`.
Written for every agent, ingest and CLI write, and for security events. UI
writes by the signed-in user are not audited (they are the owner).

### A.2 Accounts

#### `accounts`

| column | type | notes |
|---|---|---|
| id | uuid PK | |
| user_id | uuid FK users CASCADE | |
| name | varchar(100) not null | |
| kind | varchar(8) not null | `CHECK (kind IN ('bank','card','broker','cash'))` |
| currency | char(3) not null | every transaction amount on this account is in this currency |
| institution | varchar(32) null | connector family hint: `valiant`, `viseca`, `postfinance`, ... |
| iban | varchar(34) null | bank; routes camt.053 files (`Stmt/Acct/Id/IBAN`) |
| card_last4 | char(4) null | card; routes card notifications and CSV rows |
| external_label | varchar(64) null | the name a notification uses for the account ("Konto main") |
| settlement_account_id | uuid FK accounts SET NULL | card only: bank account the bill is debited from; `CHECK (settlement_account_id IS NULL OR kind = 'card')` |
| settlement_match | jsonb null | card only: `{"patterns": [...], "counterparty_ibans": [...]}`; empty means connector defaults |
| opening_balance | money null | balance before the first known transaction |
| opening_balance_date | date null | |
| reconciled_through | date null | end of the last contiguous balanced statement chain (derived, written by reconciliation) |
| archived_at | timestamptz null | hidden from lists, kept for history |
| created_at | timestamptz | |

Indexes: `ix_accounts_user_id`, `uq_accounts_user_name (user_id, name)`,
`uq_accounts_user_iban (user_id, iban) WHERE iban IS NOT NULL`,
`uq_accounts_user_card (user_id, card_last4) WHERE card_last4 IS NOT NULL`,
`ix_accounts_settlement_account_id`.

Balances are always computed, never stored:

- booked balance = `opening_balance` + sum of `booked` transactions.
- available balance = booked balance + sum of `pending` transactions.
- card owed = minus the available balance of the card account (purchases are
  negative, payment credits positive).

The old `balance`/`balance_date` anchor and `settlement_patterns` columns are
replaced by `opening_balance*` and `settlement_match`.

#### `balance_observations`

Balances reported by a source, used as checks, never as the ledger.

| column | type | notes |
|---|---|---|
| id | uuid PK | |
| user_id | uuid FK users CASCADE | |
| account_id | uuid FK accounts CASCADE | |
| observed_at | timestamptz not null | |
| balance | money not null | |
| source | varchar(16) not null | `statement_open` \| `statement_close` \| `notification` \| `manual` |
| import_batch_id | uuid FK import_batches SET NULL | |
| notification_id | uuid FK notifications SET NULL | |
| ledger_balance | money null | what the ledger said at that moment |
| difference | money null | balance minus ledger_balance |

Indexes: `ix_balance_obs_account_observed (account_id, observed_at DESC)`.

### A.3 Ledger

#### `transactions`

| column | type | notes |
|---|---|---|
| id | uuid PK | stable across pending -> booked |
| user_id | uuid FK users CASCADE | |
| account_id | uuid FK accounts CASCADE | |
| status | varchar(8) not null | `CHECK (status IN ('pending','booked','void'))` |
| kind | varchar(12) not null default 'regular' | `CHECK (kind IN ('regular','transfer','settlement','adjustment'))`; only `regular` counts in income and spending |
| date | date not null | event date: purchase date for cards, notification or booking date for banks; all stats use this |
| booking_date | date null | `CHECK (status <> 'booked' OR booking_date IS NOT NULL)` |
| value_date | date null | |
| amount | money not null | signed, account currency; negative = money out |
| currency | char(3) not null | equals the account currency (enforced in `ingest/normalize.py` and services) |
| original_amount | money null | foreign purchase amount |
| original_currency | char(3) null | `CHECK (original_currency IS NULL OR original_amount IS NOT NULL)` |
| fx_rate | rate null | account units per original unit; for an estimated row it includes the issuer markup |
| amount_estimated | boolean not null default false | `amount` is an estimate (foreign-currency live notification); a statement line replaces it and clears the flag |
| description | text not null default '' | full raw text from the source |
| merchant_raw | varchar(255) null | merchant as the source wrote it |
| merchant | varchar(255) not null | cleaned display name (kept name for compatibility) |
| merchant_id | uuid FK merchants SET NULL | |
| counterparty_name | varchar(255) null | |
| counterparty_iban | varchar(34) null | |
| card_last4 | char(4) null | |
| category_id | uuid FK categories SET NULL | |
| category_source | varchar(12) null | `rule` \| `merchant` \| `history` \| `classifier` \| `ai` \| `agent` \| `user` |
| category_confidence | numeric(4,3) null | |
| notes | varchar(1000) null | user notes only; never written by imports |
| source | varchar(32) not null | connector code: `valiant_camt053`, `valiant_mail`, `viseca_csv`, `viseca_mail`, `viseca_push`, `generic_csv`, `postfinance_csv`, `postfinance_pdf`, `valiant_csv`, `derived`, `manual`, `agent`, `demo` |
| external_ref | varchar(128) null | stable source id (camt `AcctSvcrRef` plus detail index, Viseca `TransactionId`) |
| dedup_key | char(64) null | sha256 fallback key for reference-less sources (see B.2) |
| import_batch_id | uuid FK import_batches SET NULL | batch that booked this row |
| card_statement_id | uuid FK card_statements SET NULL | card items: the bill that covers it |
| transfer_peer_id | uuid FK transactions SET NULL | other leg of a transfer or settlement |
| match_confidence | numeric(4,3) null | set when a pending row was merged |
| needs_review | boolean not null default false | |
| review_reason | varchar(64) null | `ambiguous_match`, `amount_changed`, `unrouted`, ... |
| pending_expires_at | timestamptz null | pending only |
| void_reason | varchar(32) null | `expired`, `not_in_statement`, `duplicate`, `user` |
| created_at, updated_at | timestamptz | |

Indexes:

- `ix_txn_user_date (user_id, date DESC)`
- `ix_txn_account_date (account_id, date)`
- `ix_txn_pending_match (account_id, amount) WHERE status = 'pending'`
- `uq_txn_external_ref (user_id, account_id, source, external_ref) WHERE external_ref IS NOT NULL`
- `uq_txn_dedup_key (user_id, account_id, source, dedup_key) WHERE dedup_key IS NOT NULL`
- `ix_txn_category_id`, `ix_txn_merchant_id`, `ix_txn_import_batch_id`, `ix_txn_card_statement_id`
- `ix_txn_review (user_id) WHERE needs_review`

Lifecycle: `pending` (from a live notification or a derived settlement leg)
-> `booked` (merged in place by a statement line, keeping `id`, user notes and
user or agent categories) or -> `void` (expired or contradicted by a balanced
statement). Statement lines that match nothing are inserted directly as
`booked`. A row is never duplicated; void rows are kept for audit and hidden
by default.

#### `import_batches`

One row per statement inside an uploaded file (a camt.053 file can hold
several `Stmt` elements).

| column | type | notes |
|---|---|---|
| id | uuid PK | |
| user_id | uuid FK users CASCADE | |
| account_id | uuid FK accounts CASCADE null | null until routed |
| connector | varchar(32) not null | |
| filename | varchar(255) not null | |
| file_sha256 | char(64) not null | hash of the whole uploaded file |
| part_index | smallint not null default 0 | statement index inside the file |
| size_bytes | integer not null | |
| status | varchar(10) not null | `received` \| `committed` \| `failed` |
| statement_id | varchar(64) null | camt `Stmt/Id` |
| sequence_no | integer null | camt `ElctrncSeqNb` |
| period_start, period_end | date null | camt `FrToDt`, else min/max line date |
| opening_balance | money null | camt `OPBD` (or `PRCD`) |
| closing_balance | money null | camt `CLBD` |
| rows_total, rows_inserted, rows_merged, rows_duplicate, rows_failed | integer not null default 0 | |
| reconciliation | varchar(16) not null default 'not_applicable' | `not_applicable` \| `balanced` \| `mismatch` \| `gap` |
| reconciliation_diff | money null | |
| report | jsonb not null default '{}' | structured log shown to the user |
| error | text null | |
| raw_enc | bytea null | Fernet-encrypted original file when `IMPORT_KEEP_RAW=true` (default), enables re-parse after parser fixes |
| created_at, committed_at | timestamptz | |

Indexes: `uq_import_batches_file (user_id, file_sha256, part_index)`,
`ix_import_batches_account_period (account_id, period_end DESC)`.

#### `notifications`

Inbox of live events (mail or phone push). Raw source of `pending` rows.

| column | type | notes |
|---|---|---|
| id | uuid PK | |
| user_id | uuid FK users CASCADE | |
| account_id | uuid FK accounts CASCADE null | null when it could not be routed |
| source | varchar(32) not null | `valiant_mail`, `viseca_mail`, `viseca_push` |
| external_id | varchar(255) not null | mail `Message-ID`, or the forwarder's event id |
| event_at | timestamptz not null | from content or headers |
| received_at | timestamptz not null | |
| amount | money null | signed |
| currency | char(3) null | |
| merchant_raw | varchar(255) null | |
| card_last4 | char(4) null | |
| account_label | varchar(64) null | |
| balance_after | money null | Valiant "Neuer Saldo" |
| status | varchar(16) not null | `pending_created` \| `matched` \| `linked_booked` \| `duplicate` \| `unparsed` \| `unrouted` \| `ignored` |
| transaction_id | uuid FK transactions SET NULL | |
| parser_version | smallint not null | |
| raw_text_enc | text null | Fernet; only for `unparsed`, purged after 90 days |
| created_at | timestamptz | |

Indexes: `uq_notifications_source_id (user_id, source, external_id)`,
`ix_notifications_user_status (user_id, status)`, `ix_notifications_transaction_id`.

#### `card_statements`

One row per card bill.

| column | type | notes |
|---|---|---|
| id | uuid PK | |
| user_id | uuid FK users CASCADE | |
| card_account_id | uuid FK accounts CASCADE | |
| bank_transaction_id | uuid FK transactions SET NULL | the bill debit on the bank account (kind = settlement) |
| card_payment_transaction_id | uuid FK transactions SET NULL | card-side payment credit (kind = settlement), real or derived |
| bill_date | date not null | booking date of the bank debit |
| amount_due | money not null | positive |
| items_total | money null | sum of covered card items, sign flipped |
| covered_from, covered_to | date null | date range of covered items |
| status | varchar(10) not null | `matched` \| `mismatch` \| `manual` |
| difference | money null | amount_due minus items_total |
| created_at, updated_at | timestamptz | |

Indexes: `ix_card_statements_card_date (card_account_id, bill_date DESC)`,
`uq_card_statements_bank_txn (bank_transaction_id) WHERE bank_transaction_id IS NOT NULL`.
Covered items point at their bill with `transactions.card_statement_id`.

#### `mail_cursors`

| column | type | notes |
|---|---|---|
| id | uuid PK | |
| user_id | uuid FK users CASCADE | |
| mailbox | varchar(128) not null | `username@host/folder` |
| uidvalidity | bigint not null | |
| last_uid | bigint not null | |
| last_success_at | timestamptz null | |
| last_error | varchar(500) null | |

Indexes: `uq_mail_cursors_user_mailbox (user_id, mailbox)`.
Replaces the `gmail_last_uid` setting and handles `UIDVALIDITY` changes.

### A.4 Categorization

#### `categories`

| column | type | notes |
|---|---|---|
| id | uuid PK | |
| user_id | uuid FK users CASCADE | |
| name | varchar(100) not null | |
| type | varchar(10) not null | `CHECK (type IN ('income','expense','transfer'))` |
| parent_id | uuid FK categories SET NULL | |
| icon | varchar(50) null | |
| color | char(7) null | |
| color_index | smallint null | `CHECK (color_index IS NULL OR color_index BETWEEN 0 AND 5)`; one of the six data hues of the design (P6-01), set on create to the least used index |
| is_system | boolean not null default false | seeded defaults |
| sort_order | integer not null default 0 | |

Indexes: `uq_categories_user_parent_name UNIQUE NULLS NOT DISTINCT (user_id, parent_id, name)`
(Postgres 15+), `ix_categories_parent_id`.

#### `merchants`

| column | type | notes |
|---|---|---|
| id | uuid PK | |
| user_id | uuid FK users CASCADE | |
| name | varchar(255) not null | |
| default_category_id | uuid FK categories SET NULL | |
| is_system | boolean not null default false | |
| created_at | timestamptz | |

Indexes: `uq_merchants_user_name (user_id, name)`.

#### `categorization_rules`

Replaces `merchants.patterns` (a free-text field) with explicit rules.

| column | type | notes |
|---|---|---|
| id | uuid PK | |
| user_id | uuid FK users CASCADE | |
| merchant_id | uuid FK merchants CASCADE null | rule that maps to a merchant |
| category_id | uuid FK categories SET NULL | |
| set_kind | varchar(12) null | e.g. mark a counterparty IBAN as `transfer` (own savings account) |
| match_field | varchar(20) not null | `description` \| `merchant_raw` \| `counterparty_name` \| `counterparty_iban` |
| match_type | varchar(8) not null | `contains` \| `equals` \| `prefix` \| `regex` |
| pattern | varchar(255) not null | regex compiled with a timeout-safe engine check (length cap 255, no backrefs) |
| account_id | uuid FK accounts CASCADE null | restrict to one account |
| amount_min, amount_max | money null | |
| priority | integer not null default 100 | lower first |
| created_by | varchar(8) not null | `user` \| `agent` \| `system` |
| hit_count | integer not null default 0 | |
| last_hit_at | timestamptz null | |
| created_at | timestamptz | |

Indexes: `ix_rules_user_priority (user_id, priority)`.

`categorization_log` is dropped: `transactions.category_source` and
`category_confidence` hold the result, and `audit_log` holds agent changes.

### A.5 Planning

All amounts `money`, all with `currency char(3) not null`.

| table | columns (besides id, user_id FK CASCADE, created_at) | indexes |
|---|---|---|
| `budgets` | category_id FK categories CASCADE null (null = overall), name varchar(100), amount money, currency, period varchar(8) `weekly|monthly|yearly`, start_date date, end_date date null | `ix_budgets_user_id` |
| `savings_goals` | name, target_amount money, current_amount money default 0, target_date date null, currency, linked_account_id FK accounts SET NULL null (when set, progress = account balance) | `ix_savings_goals_user_id` |
| `milestones` | name, description varchar(500) null, target_date null, target_net_worth money null, target_savings money null, achieved bool, achieved_at null | `ix_milestones_user_id` |
| `recurring_expenses` | name, amount money, currency, frequency varchar(10) `weekly|monthly|quarterly|yearly`, next_due_date date, category_id FK SET NULL, account_id FK accounts SET NULL, merchant_id FK merchants SET NULL, active bool | `ix_recurring_user_id` |

### A.6 Settings and import profiles

#### `user_settings`

| column | type | notes |
|---|---|---|
| id | uuid PK | |
| user_id | uuid FK users CASCADE | |
| key | varchar(100) not null | must be in the registry in `services/settings.py` |
| value | text not null default '' | Fernet token when `is_secret` |
| is_secret | boolean not null | set from the registry, never from input |
| updated_at | timestamptz | |

Indexes: `uq_user_settings_user_key (user_id, key)`.

#### `import_profiles`

As today (`name`, `account_id` FK accounts CASCADE null, `mapping jsonb`),
plus `uq_import_profiles_user_name (user_id, name)`.

### A.7 Portfolio (generic, connector-fillable)

Table names are kept (`stock_positions`, `stock_transactions`) because
`portfolio_service.py` is split, not rewritten. Contents are generic so a later
read-only broker connector can fill them.

| table | columns | indexes |
|---|---|---|
| `stock_positions` | id, user_id FK CASCADE, account_id FK accounts CASCADE (kind = broker), symbol varchar(32), isin char(12) null, name varchar(255), asset_type varchar(12) null, quantity qty, avg_cost_price price, currency char(3), source varchar(32) default 'manual', external_ref varchar(128) null, created_at, updated_at. Cash stays a position with `symbol = 'CASH'` and `asset_type = 'cash'` per account and currency (current convention, documented) | `uq_positions_account_symbol_ccy (account_id, symbol, currency)`, `ix_positions_user_id` |
| `stock_transactions` | id, user_id, account_id CASCADE, symbol, type varchar(10) `buy|sell|dividend|fee|deposit|withdrawal`, quantity qty, price price, fees money default 0, currency, executed_at timestamptz, source, external_ref null | `ix_trades_account_executed (account_id, executed_at)`, `uq_trades_external_ref (user_id, account_id, source, external_ref) WHERE external_ref IS NOT NULL` |
| `portfolio_snapshots` | id, user_id, account_id FK accounts CASCADE null (null = all accounts), snapshot_date date, total_value money, total_cost money, total_pnl money, currency, written_by varchar(8) `job|manual` | `uq_snapshots UNIQUE NULLS NOT DISTINCT (user_id, account_id, snapshot_date)` |
| `symbol_classifications` | as today | `uq_symbol_class_user_symbol (user_id, symbol)` |
| `holding_colors` | user_id FK users CASCADE, symbol varchar(32), color_index smallint `CHECK (color_index BETWEEN 0 AND 5)` (P6-01). The data hue of a holding; kept apart from `stock_positions` because a fully sold position row is deleted and the colour must survive that | PK `(user_id, symbol)` |
| `watchlist_items` | as today | `uq_watchlist_user_symbol` (exists) |
| `quotes` | symbol varchar(32) PK, price price, currency char(3), change price null, change_pct numeric(9,4) null, as_of timestamptz, fetched_at timestamptz | PK only. Not user-owned (market data) |

`last_price`, `last_price_at`, `unrealized_pnl` and `earnings_date` leave
`stock_positions`: prices live in `quotes`, P&L is computed.

### A.8 Jobs

#### `job_runs` (replaces `sync_logs`)

| column | type | notes |
|---|---|---|
| id | bigint identity PK | |
| user_id | uuid FK users CASCADE null | null for global jobs (quotes) |
| job | varchar(64) not null | |
| started_at | timestamptz not null | |
| finished_at | timestamptz null | |
| status | varchar(8) not null | `running` \| `ok` \| `failed` \| `skipped` |
| items | integer not null default 0 | |
| error | varchar(500) null | never contains amounts or credentials |

Indexes: `ix_job_runs_job_started (job, started_at DESC)`, `ix_job_runs_user_id`.

### A.9 FK delete behaviour summary

| FK | on delete |
|---|---|
| any `user_id` | CASCADE |
| `account_id` on transactions, import_batches, notifications, balance_observations, card_statements, positions, trades, snapshots | CASCADE |
| `account_id` on recurring_expenses, savings_goals.linked_account_id, accounts.settlement_account_id | SET NULL |
| `category_id`, `merchant_id`, `import_batch_id`, `card_statement_id`, `transfer_peer_id`, `notifications.transaction_id`, `audit_log.agent_key_id`, `categories.parent_id` | SET NULL |
| `budgets.category_id`, `categorization_rules.merchant_id` | CASCADE |

`delete-user` removes everything by one `DELETE FROM users`, plus the user's
classifier model file on disk (`CLASSIFIER_MODEL_DIR/<user_id>*`).

---

## B. Matching rules

### B.1 Terms

- **Line**: a normalized booked statement row (`NormalizedLine`).
- **Pending**: a `transactions` row with `status = 'pending'`.
- **Event**: a parsed live notification (`LiveEvent`).
- **Match policy** per connector (`connectors/<x>.py` exports `MATCH_POLICY`):

| policy field | Valiant (bank) | Viseca (card) |
|---|---|---|
| `window_before_days` (line date minus pending date) | 6 | 3 |
| `window_after_days` (pending dated after the line) | 1 | 1 |
| `amount_tolerance_abs` | 0.00 | 2.00 |
| `amount_tolerance_pct` | 0 | 5 % (authorisation vs booking: tips, fuel, hotels) |
| `match_on_original_amount` | no | yes, when the event currency differs from the account currency |
| `pending_ttl_days` | 10 | 40 |
| `merchant_required_for_tolerance` | n/a | yes, similarity >= 80 when the amount is not exact |

### B.2 Identity of a line (dedup before matching)

1. If the source gives a stable id, `external_ref` is that id:
   - camt.053: `TxDtls/Refs/AcctSvcrRef` if present, else
     `Ntry/AcctSvcrRef + ":" + detail_index`. (The current parser gives every
     `TxDtls` of one entry the same reference, which collides; fixed here.)
     `NOTPROVIDED` counts as absent.
   - Viseca CSV: `TransactionId`.
2. Otherwise `dedup_key = sha256(account_id | booking_date | value_date | amount | normalized_description | occurrence)`
   where `occurrence` is the 0-based count of earlier lines in the same
   statement with the same tuple. Two genuine identical payments on the same
   day get occurrence 0 and 1, so both are kept; re-importing the same or an
   overlapping statement reproduces the same keys, so neither is duplicated.
3. A line whose `external_ref` or `dedup_key` already exists on the account
   is a duplicate: counted in `rows_duplicate`, nothing written.

### B.3 Statement line -> pending (runs inside `ingest_statement_file`)

For one account and one statement:

1. Load candidates: pending rows on the account with
   `date` in `[min(line.date) - window_before, max(line.date) + window_after]`.
2. For every (line, pending) pair compute `score(pending, line, policy)`
   (pure function in `ingest/matching.py`), or `None` when incompatible:
   - amount: exact equality required unless the policy allows tolerance; for
     foreign purchases compare `original_amount/original_currency` when both
     sides have them. Sign must agree.
   - date: `d = line.date - pending.date` must be inside the window.
   - card: if both sides carry `card_last4` they must be equal.
   - score = `0.5 * amount_score + 0.3 * date_score + 0.2 * merchant_score`
     where `amount_score = 1` for exact else `1 - diff/tolerance`,
     `date_score = 1 - |d| / (window + 1)`, `merchant_score` = thefuzz
     `token_set_ratio(normalize(pending.merchant_raw), normalize(line.merchant_raw)) / 100`,
     or `0.5` (neutral) when either side has no merchant (Valiant mails never do).
   - With tolerance (amount not exact) require `merchant_score >= 0.8`.
3. Assignment is one-to-one and deterministic: sort all pairs by
   (score desc, |d| asc, pending.created_at asc, line index asc) and take
   greedily, skipping any pending or line already used. A pending row can
   absorb only one line, a line only one pending row.
4. Ambiguity: for each chosen pair, if another compatible pair for the same
   line or pending scored within 0.05:
   - if the competing pending rows are interchangeable (same amount, same
     date, no merchant, no user edits) the choice has no visible effect;
     set `match_confidence` to the score and continue.
   - otherwise (a competitor carries a user or agent category, notes, or a
     different merchant) still merge by the ordering above, but set
     `needs_review = true`, `review_reason = 'ambiguous_match'`. The review
     action can swap the two merges (service `review.swap_matches`).
5. Merge in place (`ingest/apply.py`): the pending row becomes `booked`;
   overwrite `booking_date`, `value_date`, `amount` (statement wins; if it
   differs set `review_reason = 'amount_changed'` only when the difference
   exceeds the tolerance), `description`, `merchant_raw`, counterparty fields,
   `source`, `external_ref`/`dedup_key`, `import_batch_id`; keep `id`, `date`,
   `notes`, and `category_id` when `category_source IN ('user','agent')`.
   Set `pending_expires_at = NULL`, `match_confidence = score`.
   The linked notification goes to `status = 'matched'`.
6. Lines with no pair are inserted as new `booked` rows.
7. Statement authority: only if the batch reconciled `balanced`, every pending
   row on the account with `date` between `period_start` and
   `period_end - window_before` that was not matched becomes `void` with
   `void_reason = 'not_in_statement'`. If the batch is `mismatch` or `gap`,
   leftover pending rows stay and the batch shows in the review queue.

### B.4 Live event -> ledger (runs in `ingest_live_event`)

1. Idempotency: `(user_id, source, external_id)` exists -> return it, no-op.
2. Route to an account (`ingest/routing.py`): by `card_last4`, then by
   `account_label = accounts.external_label`, then the single account of the
   connector's institution and kind. Otherwise store the notification as
   `unrouted` (review queue) and stop. This fixes the current
   "two bank accounts" crash.
3. Already booked: search booked rows on the account in the policy window
   with a compatible amount and no linked notification (statement imported
   before the mail arrived). Best match by the same scoring -> link,
   `status = 'linked_booked'`, no new row.
4. Second channel for the same purchase: search pending rows on the account
   created from a different source within 30 minutes of `event_at` with the
   same amount (and merchant similarity >= 80 when both have one) -> link,
   `status = 'duplicate'`.
   A card notification in a currency other than the account's gets an ESTIMATED amount
   (`ingest/fx_estimate.py`): original amount x stored rate x (1 +/- `fx_estimate_markup_percent`,
   default 1.75), rounded to the account's minor unit, `amount_estimated = true`, original amount and
   currency kept as the facts. The rate is read from `quotes` (fetched before any lock, with a
   timeout, when missing or older than 24 h); with no rate the notification stays `unrouted`
   (`status_reason = 'no exchange rate'`). A text that states both amounts uses the stated account
   amount, no estimate. An estimated pending row matches a statement line on the original amount and
   currency (exact), else on the account amount within `estimated_amount_tolerance_pct` (5) plus
   merchant similarity; never to a line with another original currency; the merge never flags
   `amount_changed`.
5. Else create a `pending` row: `date = local_date(event_at, user.timezone)`,
   `source = event.source`, `pending_expires_at = event_at + pending_ttl_days`,
   categorize with the normal rule chain. Notification `status = 'pending_created'`.
6. If `balance_after` is present, write a `balance_observations` row with the
   ledger's available balance; a difference other than 0 raises a review
   item ("a notification or booking is missing").

### B.5 Expiry (job `pending_expiry`, daily 03:15 app time)

Pending rows with `pending_expires_at < now()` become `void`,
`void_reason = 'expired'`, and appear in the review queue for 14 days. A void
row can still be revived: step B.3.1 also loads `void/expired` rows younger
than 30 days, scored with a 0.1 penalty, so a very late statement still merges
instead of duplicating.

### B.6 Card bill detection and linking (`ingest/settle.py`)

Runs for every newly booked or merged debit on a bank account that is the
`settlement_account_id` of at least one card.

1. Candidate test per card: the line's `counterparty_iban` is in
   `settlement_match.counterparty_ibans`, or `description`/`counterparty_name`
   contains one of `settlement_match.patterns` (lowercase), falling back to
   the card connector's `DEFAULT_SETTLEMENT_PATTERNS` (for Viseca:
   `viseca`, `migros bank`). First matching card wins; two cards matching the
   same debit -> `needs_review`, reason `settlement_ambiguous`.
2. Mark the bank row `kind = 'settlement'`, clear `category_id`,
   `category_source = NULL`. It never counts as spending.
3. Card-side leg: look on the card account for a payment credit
   (`kind = 'settlement'`, amount = +bill, `date` within bill date -2/+10
   days, no `transfer_peer_id`). Viseca CSV marks these rows ("Ihre Zahlung")
   with `hint_kind = settlement`. If none exists, create a derived leg:
   `status = 'pending'`, `source = 'derived'`, `external_ref = 'bill:' + bank_txn.id`,
   amount = +bill. When the Viseca CSV later brings the real payment row, B.3
   merges it into the derived leg like any pending row. Link both legs with
   `transfer_peer_id`. This keeps "card owed" correct even before the CSV
   is imported.
4. Create the `card_statements` row (`bill_date`, `amount_due`).
5. Coverage check: take the card's `booked` and `pending` rows with
   `kind = 'regular'` (purchases, refunds, fees, interest) and
   `card_statement_id IS NULL`, `date < bill_date`, ordered by
   (`date`, `booking_date`, `id`). Walk prefix sums `S_k` of `-amount`.
   - If some `S_k == amount_due` exactly: choose the largest such `k` whose
     next item is dated after the previous match (zero-sum pairs such as a
     purchase and its refund stay together). Assign items `1..k` to the bill,
     `status = 'matched'`, `difference = 0`.
   - Else `status = 'mismatch'`, assign nothing, `difference = amount_due - S_j`
     for the closest `S_j <= amount_due`, and add a review item with the likely
     cause ("card CSV not imported up to <date>", "fee or interest missing",
     "partial payment").
   - Re-run for `mismatch` bills after every card import (statements can
     arrive in any order), until matched or resolved manually
     (`status = 'manual'` via the review action).
6. Idempotency: `uq_card_statements_bank_txn` guarantees one bill per bank
   debit; re-importing a statement finds the debit as a duplicate and never
   reaches this step.

### B.7 Reconciliation of a statement (`ingest/reconcile.py`)

For camt.053 (and any connector that returns balances):

1. Internal: `opening + sum(lines) == closing`. Fail -> `mismatch`, the
   parser or file is wrong, nothing is committed for that statement.
2. Continuity: the previous committed batch for the account (by
   `period_end`) must have `closing_balance == this.opening_balance` and
   `period_end + 1 day >= period_start`. Otherwise `gap` (statement missing).
   The first statement for an account sets `opening_balance` and
   `opening_balance_date` on the account when they are empty.
3. Ledger: after commit, the account's booked balance as of `period_end`
   must equal `closing_balance`. A difference (for example a manually deleted
   row) -> `mismatch` with `reconciliation_diff`.
4. `accounts.reconciled_through` = end of the longest chain of contiguous
   `balanced` batches from the first statement.

Viseca CSV has no balances: `not_applicable`; its completeness check is the
bill coverage in B.6.

---

## C. Backend module layout

### C.1 Target tree (`backend/app/`)

```
core/
  config.py          settings (extended, production defaults)
  database.py        engine, session factory, Base (echo only via SQL_ECHO)
  crypto.py          Fernet, mandatory key
  money.py           NEW Decimal helpers and pydantic money types
  clock.py           NEW the only source of "now" and "today"
  passwords.py       NEW argon2id (from security.py)
  tokens.py          NEW random tokens, sha256 hashing, key format
  totp.py            NEW TOTP and recovery codes
  csrf.py            NEW Origin check for cookie-authenticated writes
  headers.py         NEW API security headers middleware
  errors.py          NEW DomainError, NotFound, Conflict, Invalid + handlers
  client_ip.py       kept
  uploads.py         kept
models/
  enums.py           NEW StrEnums mirrored by the CHECK constraints
  user.py            User, Session, RecoveryCode
  agent_key.py       AgentKey
  audit.py           AuditLog
  account.py         Account, BalanceObservation
  ledger.py          Transaction, ImportBatch, Notification, CardStatement, MailCursor
  categorization.py  Category, Merchant, CategorizationRule
  planning.py        Budget, SavingsGoal, Milestone, RecurringExpense
  settings.py        UserSetting
  import_profile.py  ImportProfile
  portfolio.py       StockPosition, StockTransaction, PortfolioSnapshot, SymbolClassification, Quote
  watchlist.py       WatchlistItem
  jobs.py            JobRun
connectors/
  base.py            data classes and Protocols (C.2)
  registry.py        code -> connector, sniffing, enabled list
  valiant_camt053.py camt.053 (generic ISO 20022 with Valiant quirks)
  valiant_csv.py     legacy Valiant CSV (optional)
  valiant_mail.py    Valiant debit/credit mail parser
  viseca_csv.py      Viseca CSV export
  viseca_notification.py  Viseca mail and phone-push text parser
  generic_csv.py     column-mapped CSV (from mapped_import.py)
  postfinance_csv.py optional
  postfinance_pdf.py optional (bank and card PDF)
ingest/
  pipeline.py        ingest_statement_file (orchestration only)
  batches.py         ImportBatch lifecycle, file hash idempotency
  routing.py         resolve_account (ownership + IBAN/last4/label)
  normalize.py       NormalizedLine, currency check, dedup_key
  dedup.py           split_known
  matching.py        pure scoring and assignment + DB wrapper
  apply.py           insert or merge
  categorize_step.py rule chain over new rows
  settle.py          card bill detection and coverage
  reconcile.py       statement balance checks
  expire.py          statement authority and TTL voiding
  live.py            ingest_live_event
mail/
  imap_client.py     blocking imaplib, called only through asyncio.to_thread
  dkim.py            Authentication-Results checks (from gmail_poller.py)
  reader.py          poll_mailbox: fetch, verify, dispatch to live connectors
services/
  actor.py           Actor dataclass
  ownership.py       get_owned
  audit.py           record(...)
  auth/sessions.py, auth/login.py, auth/totp_setup.py, auth/agent_keys.py, auth/users.py
  accounts.py        (from account_service.py)
  transactions.py    (from transaction_service.py)
  categories.py
  categorization.py  rule chain (from categorize.py, non-AI part)
  ai_categorize.py   optional BYO-AI (from categorize.py, AI part)
  classifier.py      kept
  merchants.py       (from merchant_service.py)
  rules.py           NEW categorization_rules CRUD
  budgets.py         (from budget_service.py)
  goals.py           goals and milestones (logic now inline in routers)
  recurring.py       (from recurring_service.py) + recurring_detection.py kept
  stats.py           (from stats_service.py), kind-based exclusion
  card_statements.py list, resolve
  review.py          review queue, statement reminders, monthly review
  settings.py        registry, encryption, fixed mask
  import_profiles.py (from import_profile_service.py)
  defaults.py        default categories and merchants (from seed_merchants.py)
  portfolio/positions.py, trades.py, valuation.py, timeline.py, snapshots.py, sharing.py
  market/prices.py, currency.py, classification.py, watchlist.py
  docs.py            (from docs_service.py)
  url_guard.py       kept
api/
  deps/auth.py       current_user (session), require_key(scope), require_ingest(source)
  endpoints/*.py     UI routers, thin; same URL paths as today
  endpoints/agent/   agent routers, thin, same services
  endpoints/ingest.py  POST /api/ingest/notifications
jobs/
  runner.py          scheduler with advisory lock
  registry.py        job table
  mail_poll.py, pending_expiry.py, snapshots.py, quotes.py, classifier_train.py,
  raw_purge.py, session_cleanup.py, backup_check.py
cli/
  __main__.py        python -m app.cli
  users.py, keys.py, totp.py, demo.py, jobs.py
```

Router rule, enforced by `tests/architecture/test_layering.py`: no module
under `app/api/` imports `sqlalchemy` `select`/`update`/`delete` or any
`app.models` write; routers parse input, call one service function, shape the
response. Services never import from `app.api`.

### C.2 Connector contract (`connectors/base.py`)

```python
class AccountHint(BaseModel, frozen=True):
    kind: AccountKind
    institution: str | None
    currency: str | None
    iban: str | None = None
    card_last4: str | None = None
    label: str | None = None

class StatementLine(BaseModel, frozen=True):
    external_ref: str | None
    date: date                    # event date (purchase date for cards)
    booking_date: date | None
    value_date: date | None
    amount: Decimal               # signed, statement currency
    currency: str
    original_amount: Decimal | None = None
    original_currency: str | None = None
    description: str
    merchant_raw: str | None = None
    counterparty_name: str | None = None
    counterparty_iban: str | None = None
    card_last4: str | None = None
    bank_tx_code: str | None = None   # e.g. PMNT/CCRD/POSD
    hint_kind: TxnKind | None = None  # settlement for "Ihre Zahlung"
    state: str | None = None          # Viseca BOOKED/BILLED

class ParsedStatement(BaseModel, frozen=True):
    account: AccountHint
    statement_id: str | None
    sequence_no: int | None
    period_start: date | None
    period_end: date | None
    opening_balance: Decimal | None
    closing_balance: Decimal | None
    lines: list[StatementLine]
    warnings: list[str] = []

class LiveEvent(BaseModel, frozen=True):
    source: str
    external_id: str
    event_at: datetime            # aware
    amount: Decimal | None        # signed
    currency: str | None
    merchant_raw: str | None
    card_last4: str | None
    account_label: str | None
    balance_after: Decimal | None

class StatementConnector(Protocol):
    code: ClassVar[str]
    label: ClassVar[str]
    account_kind: ClassVar[AccountKind]
    institution: ClassVar[str | None]
    MATCH_POLICY: ClassVar[MatchPolicy]
    def sniff(self, filename: str, head: bytes) -> float: ...            # 0..1
    def parse(self, data: bytes, options: ParseOptions) -> list[ParsedStatement]: ...

class LiveConnector(Protocol):
    code: ClassVar[str]
    mail_senders: ClassVar[tuple[str, ...]]     # default From addresses, overridable in settings
    def parse_mail(self, msg: RawMessage) -> LiveEvent | None: ...
    def parse_push(self, payload: PushPayload) -> LiveEvent | None: ...   # may raise NotSupported
```

Rules for connectors: pure functions, no DB, no network, no clock (anything
time-dependent comes in through `ParseOptions.today`), `Decimal` only, raise
`ParseError(message, line_no)` for bad input. Parsers never log amounts,
merchants or IBANs.

Visibility: `registry.enabled_statement_connectors(settings)` (env
`CONNECTORS_DISABLED`, default empty) and
`registry.enabled_live_connectors(user_settings)` (only connectors whose
settings are filled). `GET /api/connectors` returns only enabled ones, so the
UI hides unconfigured sources.

### C.3 Ingest pipeline boundaries

```python
# ingest/pipeline.py
async def ingest_statement_file(db: AsyncSession, actor: Actor, *, data: bytes,
        filename: str, account_id: UUID | None = None,
        connector_code: str | None = None, use_ai: bool = False) -> ImportReport

# ingest/live.py
async def ingest_live_event(db: AsyncSession, actor: Actor, event: LiveEvent) -> Notification
```

`ingest_statement_file` steps, each a function in its own module:

1. `batches.start(db, actor, data, filename)` -> existing committed batch for
   the same `file_sha256` returns its stored report with `duplicate_file=true`.
2. `registry.detect(filename, data)` (or `connector_code`) then
   `asyncio.to_thread(connector.parse, data, options)` (PDF and XML parsing
   are CPU-bound).
3. Per `ParsedStatement`, inside its own `async with db.begin_nested()` or
   transaction:
   `routing.resolve_account` -> `reconcile.check_internal` ->
   `normalize.normalize_lines` -> `dedup.split_known` ->
   `matching.match_against_pending` -> `apply.apply` ->
   `categorize_step.run` -> `settle.run` -> `reconcile.check_ledger` ->
   `expire.apply_statement_authority` -> `batches.commit`.
4. A failing statement rolls back only itself; its batch row is written with
   `status = 'failed'` and the error in a separate short transaction. No bare
   `except`; only `ParseError`, `DomainError` and `IntegrityError` are caught.
5. After commit: `jobs.enqueue("classifier_train", user_id)` (no training
   inside the request).

### C.4 Money and time utilities

`core/money.py`:

```python
def quantum(currency: str) -> Decimal                 # 0.01, JPY 1, etc.
def to_money(value: Decimal | int | str, currency: str = "CHF") -> Decimal   # rejects float
def parse_amount(text: str, *, decimal_sep: str = ".", group_seps: str = "' ’") -> Decimal
def money_sum(values: Iterable[Decimal]) -> Decimal
def convert(amount: Decimal, rate: Decimal, to_currency: str) -> Decimal
MoneyIn = Annotated[Decimal, BeforeValidator(_coerce_number_or_string)]
MoneyOut = Annotated[Decimal, PlainSerializer(float, return_type=float, when_used="json")]
```

Rounding is `ROUND_HALF_UP`. `MoneyOut` serializes to a JSON number so the
existing frontend keeps working; the PWA API can switch to strings later
(see G). All arithmetic stays `Decimal`.

`core/clock.py`:

```python
def utcnow() -> datetime
def app_tz() -> ZoneInfo                          # settings.APP_TIMEZONE
def user_tz(user: User) -> ZoneInfo
def today(tz: ZoneInfo | None = None) -> date      # default app_tz()
def local_date(moment: datetime, tz: ZoneInfo | None = None) -> date
def month_bounds(year: int, month: int) -> tuple[date, date]
```

`tzdata` is added as a dependency so zoneinfo works in slim images. Ruff
rules `DTZ` (naive datetimes, `date.today()`) and `TID251` banned APIs
(`datetime.date.today`, `datetime.datetime.utcnow`, `sqlalchemy.Float`
inside `app.models`) keep it that way.

### C.5 Jobs runner

`jobs/runner.py`: one asyncio task started in the FastAPI lifespan when
`JOBS_ENABLED=true`. It takes `pg_try_advisory_lock(<constant>)` on a
dedicated connection; without the lock it sleeps and retries (so a second
replica or a CLI process never double-runs). Each job:

```python
@dataclass(frozen=True)
class Job:
    name: str
    schedule: Every | DailyAt         # DailyAt uses app_tz()
    per_user: bool
    run: Callable[[AsyncSession, JobContext], Awaitable[JobResult]]
    timeout_s: int = 300
```

Every run gets its own session, a `job_runs` row, a timeout, and its own
exception boundary. Blocking work (IMAP, sklearn training, PDF) goes through
`asyncio.to_thread`. `python -m app.cli run-job <name> [--email]` runs one job
once.

| job | schedule | purpose |
|---|---|---|
| `mail_poll` | every `mail_poll_minutes` per user (0 = off) | B.4 via `mail/reader.py` |
| `pending_expiry` | daily 03:15 | B.5 |
| `portfolio_snapshot` | daily 23:45 | writes `portfolio_snapshots` (no more writes on page open) |
| `quotes_refresh` | every 15 min | concurrent Yahoo fetch (`asyncio.gather`, semaphore 4, shared `httpx.AsyncClient`), upsert `quotes` |
| `classifier_train` | queued after imports, nightly 02:30 | per-user model |
| `raw_purge` | daily | clears `notifications.raw_text_enc` after 90 days |
| `session_cleanup` | hourly | deletes expired sessions |
| `backup_check` | hourly | reads `BACKUP_STATUS_FILE` (written by the backup service); stale > 36 h -> health `degraded` and a review item |

### C.6 File disposition (current paths)

| current path | action | target |
|---|---|---|
| `backend/app/brokers/` (all), `backend/app/services/saxo_scheduler.py`, `backend/app/api/endpoints/brokers.py`, `backend/app/schemas/brokers.py`, `backend/tests/brokers/` | delete (P1-03) | none |
| `frontend/src/app/settings/saxo/callback/page.tsx`, `frontend/src/components/saxo-section.tsx`, `frontend/src/components/saxo-reconnect-banner.tsx` | delete (P1-03) | none |
| `backend/seed.py` | delete (P1-08) | `app/cli/users.py`, `app/cli/demo.py` |
| `backend/scripts/export_ai_archive.py` | delete (no data) | none |
| `backend/alembic/versions/*.py` (17) | delete (P1-04) | `0001_baseline.py` |
| `backend/app/core/security.py` | split (P1-07) | `core/passwords.py`, `core/tokens.py` |
| `backend/app/models/stock.py` | rename | `models/portfolio.py` |
| `backend/app/models/finance.py` | split | `models/ledger.py` (Transaction), `models/categorization.py` (Category), `models/planning.py` |
| `backend/app/models/merchant.py` | merge | `models/categorization.py` |
| `backend/app/models/sync.py` | replace | `models/jobs.py` |
| `backend/app/services/csv_import.py` | split (P2-01, P2-04) | `connectors/valiant_csv.py`, `connectors/viseca_csv.py`, `connectors/postfinance_csv.py`, `connectors/registry.py`, `ingest/*` |
| `backend/app/services/camt053.py` | move | `connectors/valiant_camt053.py` |
| `backend/app/services/mapped_import.py` | move | `connectors/generic_csv.py` |
| `backend/app/services/pdf_import.py` | move | `connectors/postfinance_pdf.py` |
| `backend/app/services/settlement.py` | replace | `ingest/settle.py` |
| `backend/app/services/gmail_poller.py` | split (P2-08) | `connectors/valiant_mail.py`, `mail/dkim.py`, `mail/imap_client.py`, `mail/reader.py` |
| `backend/app/services/gmail_scheduler.py` | replace | `jobs/runner.py`, `jobs/mail_poll.py` |
| `backend/app/services/categorize.py` | split | `services/categorization.py`, `services/ai_categorize.py` |
| `backend/app/services/portfolio_service.py` | split (P2-03) | `services/portfolio/*` |
| `backend/app/services/prices.py`, `currency.py`, `classification.py`, `watchlist_service.py` | move | `services/market/*` |
| `backend/app/services/*_service.py` (account, transaction, merchant, budget, recurring, stats, import_profile, docs) | rename, drop `_service` | `services/<name>.py` |
| `backend/app/services/seed_merchants.py` | rename | `services/defaults.py` |
| `backend/app/api/endpoints/agent_finance_router.py`, `agent_portfolio_router.py`, `agent.py` | replace (P2-09) | `api/endpoints/agent/*.py` |
| `backend/app/api/endpoints/sync.py` | keep paths, call jobs | same |
| `backend/requirements.txt` | replace (P1-01) | `backend/pyproject.toml` + `backend/uv.lock` |
| `backend/tests/conftest.py` | rewrite (P1-02) | Postgres harness |
| `docs/architecture.md`, `backend/MIGRATIONS.md`, `README.md` | update in the package that changes the described behaviour | |

---

## D. Auth and security

### D.1 Passwords

- `argon2-cffi` `PasswordHasher()` defaults (argon2id, t=3, m=64 MiB, p=4).
  `core/passwords.py`: `hash_password(pw) -> str`, `verify_password(hash, pw) -> bool`,
  `needs_rehash(hash) -> bool` (rehash on successful login).
- Length 12..1024 characters; longer input is rejected before hashing.
- `passlib`, `bcrypt` and `PyJWT` are removed from dependencies.

### D.2 Session model: opaque server-side sessions

Decision: opaque random token in an HttpOnly cookie, row in `sessions`.
1. Revocation is immediate and complete (logout, lockout, password reset,
   delete-user) without a denylist or refresh-token rotation logic.
2. One indexed lookup per request costs nothing at single-user scale, and
   there is no signing key to manage or leak.
3. A session list ("signed-in devices", revoke one) comes for free.

Details:

- Cookie: `__Host-fp_session` (HttpOnly, Secure, SameSite=Strict, Path=/,
  no Domain). With `COOKIE_SECURE=false` (allowed only when
  `ENVIRONMENT=development`) the name is `fp_session` without `Secure`.
- Token: 32 random bytes base64url; DB stores sha256 hex only.
- Validity: `state = 'active'`, `now < expires_at`, `now < idle_expires_at`,
  `session.token_version == user.token_version`. `last_seen_at` and
  `idle_expires_at` slide, written at most every 5 minutes.
- Login rotates: any previous session cookie on the request is deleted; the
  `mfa_pending` session is replaced (new token) when TOTP succeeds.
- The backend sets and clears the cookie (`Set-Cookie`); the frontend never
  touches it. The Next proxy passes `Set-Cookie` through (D.11).
- `token_version` bump (reset-password, TOTP enable/disable,
  `POST /api/auth/logout-all`) invalidates every session at once.

Endpoints (`api/endpoints/auth.py`):

| method path | body | result |
|---|---|---|
| POST `/api/auth/login` | `{email, password}` | `200 {"status":"ok"}` + cookie, or `200 {"status":"totp_required"}` + `mfa_pending` cookie; `401 {"detail":"Invalid credentials"}` otherwise |
| POST `/api/auth/totp` | `{code}` or `{recovery_code}` | `200 {"status":"ok"}` + rotated active cookie |
| POST `/api/auth/logout` | none | `204`, cookie cleared, row deleted |
| POST `/api/auth/logout-all` | none | `204`, `token_version += 1` |
| GET `/api/auth/me` | none | `{id, email, display_name, base_currency, timezone, totp_enabled}` |
| GET `/api/auth/sessions`, DELETE `/api/auth/sessions/{id}` | | list and revoke |
| POST `/api/auth/totp/setup` | `{password}` | `{secret, otpauth_uri}` (not active yet) |
| POST `/api/auth/totp/enable` | `{code}` | `{recovery_codes: [...]}` shown once |
| POST `/api/auth/totp/disable` | `{password, code}` | `204` |
| GET/POST/DELETE `/api/agent-keys` | `{name, scope, ingest_source?, expires_days?}` | key shown once on POST; session auth only |

`/api/auth/refresh` is deleted.

### D.3 CSRF

SameSite=Strict on the session cookie plus a strict Origin check
(`core/csrf.py`) on every cookie-authenticated `POST/PUT/PATCH/DELETE`:
`Origin` must be in `APP_ORIGINS`; if `Origin` is absent, `Sec-Fetch-Site`
must be `same-origin`; otherwise `403`. Key-authenticated requests carry no
cookie and skip the check. No CSRF token plumbing is needed in the frontend.
Known side effect of Strict: opening the app from a link in another site sends
no cookie on that first navigation, so `middleware.ts` redirects to `/login`;
the login page calls `GET /api/auth/me` on load (same-origin fetch sends the
cookie) and bounces back to `next` when the session is valid.

### D.4 TOTP and recovery codes

- `pyotp`, SHA-1, 6 digits, 30 s, accept steps `t-1..t+1`, reject any step
  `<= users.totp_last_step` (replay).
- Secret 160 bits, stored Fernet-encrypted in `totp_secret_enc`.
- 10 recovery codes, 16 base32 characters shown as `XXXX-XXXX-XXXX-XXXX`,
  sha256-hashed, single use. Using one adds an audit row.
- Enrollment in Phase 1: CLI (`enable-totp`) or the API above. The current
  UI gets no enrollment screen (the PWA will).

### D.5 Lockout and constant-time login

- Unknown email: verify against a fixed dummy argon2 hash, same response.
- Each failed password or TOTP increments `failed_login_count`; from 5
  failures `locked_until = now + min(15 min * 2^(count - 5), 24 h)`.
- While locked, even a correct password answers the same `401`; an audit
  row `auth.login_locked` is written. Success resets the counter.
- `python -m app.cli unlock-user` and `reset-password` clear the lock.
- Existing sessions are not affected by a lock (an attacker cannot sign the
  owner out, only delay a new login).

### D.6 Rate limiting behind a trusted proxy

- `slowapi` stays, keyed by `core/client_ip.get_client_ip` (current logic:
  forwarded headers only from an internal peer and only with
  `TRUST_PROXY_HEADERS=true`).
- Limits: login and totp `10/minute` per IP, ingest `60/minute` per key
  (key id as the bucket), public portfolio `60/minute` per IP.
- The in-memory store requires one uvicorn worker; the Dockerfile pins
  `--workers 1` and the README says so. Per-account lockout covers the case
  where all tunnel traffic shares a bucket.
- Owner config sets `TRUST_PROXY_HEADERS=true` because cloudflared reaches
  the web container, which forwards `CF-Connecting-IP`.

### D.7 Production defaults (`core/config.py`)

| setting | default | rule |
|---|---|---|
| `ENVIRONMENT` | `production` | one of `production`, `development`, `test` |
| `TOKEN_ENCRYPTION_KEY` | none | required, must parse as Fernet key(s); startup fails otherwise |
| `SQL_ECHO` | `false` | refused when `ENVIRONMENT=production`; `hide_parameters=True` always |
| docs, redoc, `/openapi.json` | off | only when `ENVIRONMENT=development` (`openapi_url=None` otherwise) |
| `COOKIE_SECURE` | `true` | `false` only with `development` |
| `APP_ORIGINS` | none | required in production (replaces `CORS_ORIGINS`) |
| `APP_TIMEZONE` | `Europe/Zurich` | |
| `DEFAULT_CURRENCY` | `CHF` | |
| `JOBS_ENABLED` | `true` | tests set `false` |
| `IMPORT_KEEP_RAW` | `true` | |
| `SECRET_KEY` | removed | no JWT anymore |

CORS middleware is removed: browsers reach the API only through the
same-origin Next proxy; the assistant talks to `127.0.0.1:${API_PORT}`.
`/api/docs/agent*` requires any valid agent key or a session.

### D.8 Secret settings and the fixed mask

- The registry in `services/settings.py` marks keys `secret=True`; those are
  always encrypted and never returned. `GET /api/settings` returns the
  constant `"********"` when a secret is set and `""` when not; no characters
  of the secret are ever returned (today: first 4 + last 4).
- `PUT /api/settings` treats `"********"` and `""` for a secret key as "no
  change"; `DELETE /api/settings/{key}` clears one.
- Gmail keys are renamed to generic IMAP keys in P2-08: `mail_imap_host`,
  `mail_imap_port`, `mail_username`, `mail_password` (secret), `mail_folder`,
  `mail_poll_minutes`, `mail_sender_overrides`, `mail_trusted_authserv`.
  The settings group key stays `gmail` until the PWA so the current settings
  page and its sync button keep working.

### D.9 Security headers and CSP

- Browser-facing pages: set in `frontend/src/middleware.ts` at runtime (env
  is read per request, unlike `next.config.ts` headers which are fixed at
  build time). Per-request nonce, passed to Next with the
  `Content-Security-Policy` request header as in the Next.js CSP guide:
  `default-src 'self'; script-src 'self' 'nonce-<n>' 'strict-dynamic';
  style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:;
  font-src 'self' data:; connect-src 'self'; object-src 'none';
  base-uri 'self'; form-action 'self'; frame-ancestors 'none'`
  (`'unsafe-eval'` added only in `next dev`). Plus `X-Content-Type-Options:
  nosniff`, `Referrer-Policy: same-origin`, `Permissions-Policy: camera=(),
  microphone=(), geolocation=()`, `Cross-Origin-Opener-Policy: same-origin`,
  and `Strict-Transport-Security: max-age=31536000` when `HSTS_ENABLED=true`.
  `style-src 'unsafe-inline'` is needed by recharts and motion inline styles.
- API responses: `core/headers.py` middleware sets
  `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'`,
  `X-Content-Type-Options: nosniff`, `Cache-Control: no-store`,
  `Referrer-Policy: no-referrer`, and an `X-Request-ID`.
- `next.config.ts`: `output: "standalone"`, `poweredByHeader: false`.

### D.10 User lifecycle CLI (`python -m app.cli`)

Passwords are read with `getpass` (twice) or `--password-stdin`, never argv.

| command | effect |
|---|---|
| `create-user --email E --display-name N [--currency CHF] [--timezone Europe/Zurich] [--no-defaults]` | creates user, default categories and merchants (`services/defaults.py`) |
| `delete-user --email E` | asks to type the email again; cascades; removes classifier files |
| `reset-password --email E` | new hash, `token_version += 1`, deletes sessions, clears lock |
| `unlock-user --email E` | clears lock |
| `enable-totp --email E` / `disable-totp --email E` / `new-recovery-codes --email E` | TOTP management; prints the otpauth URI and codes once |
| `create-agent-key --email E --name N --scope read\|write\|ingest [--ingest-source viseca_push] [--expires-days 365]` | prints key once |
| `list-agent-keys --email E` / `revoke-agent-key --id ID` | |
| `list-users` | email, created, TOTP on/off, locked |
| `demo-data --email E [--force]` | optional synthetic dataset; feeds generated camt.053 and Viseca CSV bytes through `ingest_statement_file`, so the demo exercises the real pipeline; refuses when the user has transactions unless `--force` |
| `run-job NAME [--email E]` | runs one job |
| `check-config` | validates env, lists enabled connectors |

Every command writes an audit row with `actor_kind = 'cli'`.

### D.11 Ingest endpoint for the phone forwarder

- `POST /api/ingest/notifications`, header `X-API-Key: fp_i_...`.
- `api/deps/auth.require_ingest(source)` accepts only scope `ingest` keys
  whose `ingest_source` matches; such keys are rejected everywhere else, and
  read/write keys are rejected here.
- Body (max 8 KB): `{"event_id": str<=128, "app": str<=128, "title": str<=200,
  "text": str<=2000, "posted_at": datetime}`. `posted_at` older than 7 days or
  more than 10 minutes in the future -> `422`.
- The handler builds a `PushPayload`, calls
  `viseca_notification.parse_push`, then `ingest_live_event`. Unparsed text is
  kept encrypted for parser work and answered `202 {"status":"unparsed"}`.
  Same `event_id` twice -> `200` with the existing status (idempotent).
- Rate limit 60/minute per key; audit row per accepted event.

### D.12 Agent key scopes

| scope | may call |
|---|---|
| read | `GET /api/agent/*` |
| write | read + agent writes (categorize, rules, notes, review resolve, manual transactions, imports) |
| ingest | only `POST /api/ingest/notifications` for its source |

No key can manage users, sessions, agent keys, TOTP, or secret settings.
Keys are looked up by sha256, must be unrevoked and unexpired; `last_used_*`
is updated at most once a minute.

---

## E. Tooling

### E.1 Lockfile: uv

Decision: `uv` with `backend/pyproject.toml` and a committed `backend/uv.lock`.
The lock is cross-platform, carries hashes for every artifact, and
`uv sync --frozen` fails when `pyproject.toml` and the lock disagree, so CI
and the image install the same tree. `pip-compile` would need one lock per
platform and a separate dev lock.

- `[project] dependencies`: fastapi, starlette, uvicorn[standard],
  sqlalchemy[asyncio], asyncpg, alembic, pydantic[email], pydantic-settings,
  argon2-cffi, pyotp, python-multipart, httpx, python-dateutil, tzdata,
  thefuzz, scikit-learn, joblib, slowapi, cryptography, pdfplumber,
  defusedxml, anthropic (optional extra `ai`).
- `[dependency-groups] dev`: pytest, pytest-asyncio, respx, ruff, mypy,
  pip-audit, types-python-dateutil.
- Python `==3.12.*` (`requires-python`), uv version pinned in CI and Dockerfile.

### E.2 Ruff and mypy (`backend/pyproject.toml`)

```toml
[tool.ruff]
target-version = "py312"
line-length = 110
[tool.ruff.lint]
select = ["E","F","W","I","B","UP","S","ASYNC","DTZ","TID","SIM","RUF","PT"]
ignore = ["S101"]           # asserts in tests
[tool.ruff.lint.per-file-ignores]
"tests/**" = ["S105","S106"]
[tool.ruff.lint.flake8-tidy-imports.banned-api]
"datetime.date.today".msg = "use app.core.clock.today()"
"datetime.datetime.utcnow".msg = "use app.core.clock.utcnow()"
"passlib".msg = "use app.core.passwords"
"imaplib".msg = "only app.mail.imap_client may import imaplib"
[tool.mypy]
python_version = "3.12"
plugins = ["pydantic.mypy"]
warn_unused_ignores = true
[[tool.mypy.overrides]]
module = ["app.core.*","app.connectors.*","app.ingest.*","app.mail.*","app.services.auth.*","app.jobs.*","app.cli.*"]
strict = true
```

`imaplib` is allowed in `app/mail/imap_client.py` with a per-file ignore.
`ASYNC` catches blocking calls in async functions; `DTZ` catches naive
datetimes. P1-01 lands ruff with `DTZ`, `TID` and `S` temporarily ignored in
per-file entries for the old modules; P1-05 removes those ignores.

### E.3 CI (`.github/workflows/ci.yml`)

Jobs (actions pinned to SHAs as today):

| job | steps |
|---|---|
| `backend-lint` | `uv sync --frozen`, `uv run ruff check`, `uv run ruff format --check`, `uv run mypy app` |
| `backend-test` | Postgres 17 service; `TEST_DATABASE_URL=postgresql+asyncpg://finpilot_test:finpilot_test@localhost:5432/finpilot_test`; `uv run pytest -q` |
| `backend-audit` | `uv export --frozen --no-dev --format requirements-txt -o req.txt` then `uv run pip-audit -r req.txt --require-hashes --disable-pip --strict` |
| `frontend` | Node 22; `npm ci`, `npx tsc --noEmit`, `npx eslint src`, `npm run build`, `npm audit --omit=dev --audit-level=high` |
| `smoke` | needs the others; generates a throwaway `.env` from `.env.example` (random `POSTGRES_PASSWORD`, Fernet key, `APP_ORIGINS=http://localhost:3010`, `COOKIE_SECURE=false`, `ENVIRONMENT=development`), `docker compose up -d --build --wait`, `docker compose exec -T api python -m app.cli create-user --email smoke@example.com --display-name Smoke --password-stdin`, then a script `scripts/smoke.sh` that logs in through `http://localhost:3010/api/auth/login`, calls `/api/auth/me` with the cookie, uploads `backend/tests/fixtures/camt053/minimal.xml`, checks `reconciliation == "balanced"`, and `docker compose down -v` |

Plus `.github/dependabot.yml` for `uv` (pip ecosystem on `backend/`), `npm`,
`docker` and `github-actions`, weekly.

### E.4 Images and compose

Backend `backend/Dockerfile` (multi-stage):

1. `builder`: `python:3.12-slim-bookworm@sha256:<digest>`, copy
   `ghcr.io/astral-sh/uv:<version>@sha256:<digest>` binary,
   `uv sync --frozen --no-dev --no-install-project` into `/opt/venv`.
2. `runtime`: same base digest, no compiler, copies `/opt/venv` and `app/`,
   `alembic/`, `alembic.ini`, `docker/entrypoint.sh`; non-root user;
   `CMD ["/app/docker/entrypoint.sh"]` which runs `alembic upgrade head` then
   `exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1 --proxy-headers --forwarded-allow-ips=*`.
   `HEALTHCHECK` via `python -c` urllib to `http://127.0.0.1:8000/health`.

Frontend `frontend/Dockerfile`:

1. `deps`: `node:22-alpine@sha256:<digest>`, `npm ci`.
2. `build`: `npm run build` (standalone output).
3. `runner`: same base, `NODE_ENV=production`, copies `.next/standalone`,
   `.next/static`, `public`; user `node`; `CMD ["node","server.js"]`;
   `HOSTNAME=0.0.0.0`; `HEALTHCHECK` `wget -qO- http://127.0.0.1:3000/healthz`
   (new `src/app/healthz/route.ts`).

`docker-compose.yml`:

- `db`: `postgres:17-alpine@sha256:<digest>`, healthcheck as today, no host
  port by default (owner config can publish one).
- `api`: env from D.7 (`SECRET_KEY` and `CORS_ORIGINS` removed;
  `TOKEN_ENCRYPTION_KEY: ${TOKEN_ENCRYPTION_KEY:?...}` and
  `APP_ORIGINS: ${APP_ORIGINS:?...}` required), healthcheck,
  `depends_on: db: service_healthy`, port `${BIND_HOST:-127.0.0.1}:${API_PORT:-8001}`.
- `web`: healthcheck, `depends_on: api: service_healthy`.
- `backup` (profile `backup`, so strangers opt in with
  `docker compose --profile backup up -d`): built from `backup/Dockerfile`
  (`postgres:17-alpine` digest + `apk add --no-cache age`), runs
  `backup/pg_backup.sh` in a loop: daily at `BACKUP_HOUR` (default 02:00)
  `pg_dump -Fc | age -r "$BACKUP_AGE_RECIPIENT" > /backups/finpilot-YYYYmmdd-HHMM.dump.age`,
  keeps `BACKUP_KEEP_DAILY=14`, `BACKUP_KEEP_WEEKLY=8`,
  `BACKUP_KEEP_MONTHLY=12`, writes `/backups/.last_success` (read by the
  `backup_check` job through a read-only mount). Encryption uses an age
  public key, so the server cannot decrypt its own backups. Volume
  `backups:` by default; owner config binds it to the external disk.
  `backup/README.md` documents restore:
  `age -d -i key.txt dump.age | pg_restore --clean --if-exists -d ...`.
- `docker-compose.test.yml`: `postgres:17-alpine` on `127.0.0.1:55432`,
  `tmpfs` data dir, user/password/db `finpilot_test`.

---

## F. Work packages

### F.0 How tests get a database (after P1-02)

The current `backend/tests/conftest.py` builds an in-memory SQLite database
with `Base.metadata.create_all`; CI starts Postgres but the tests never use
it. That cannot test NUMERIC, partial unique indexes, `NULLS NOT DISTINCT`,
cascades or advisory locks. New harness:

- `TEST_DATABASE_URL` (asyncpg URL) is required by the `db` fixture; without
  it, DB tests fail with a message telling how to start
  `docker compose -f docker-compose.test.yml up -d` and which URL to export.
  Pure tests (connectors, matching scoring, money, clock) need no database.
- Session-scoped `engine` fixture: `DROP SCHEMA public CASCADE; CREATE SCHEMA public`,
  then `alembic upgrade head` (after P1-04; `create_all` before it).
- Function-scoped `db`: one connection, outer transaction,
  `AsyncSession(bind=conn, join_transaction_mode="create_savepoint")`,
  rolled back after the test. Code under test may call `commit()`.
- `user` factory fixture (creates a user with argon2 hash, returns it),
  `client` fixture (`httpx.AsyncClient(transport=ASGITransport(app))` with
  `get_db` overridden to the test session, lifespan not run, so no jobs),
  `auth_client` (client with a valid session cookie and `Origin` header),
  `agent_client(scope)`.
- Existing tests that call handlers directly with `FakeUser` keep working.

Standard command for every package:

```
docker compose -f docker-compose.test.yml up -d
export TEST_DATABASE_URL=postgresql+asyncpg://finpilot_test:finpilot_test@127.0.0.1:55432/finpilot_test
cd backend && uv run pytest <paths> -q
```

(Before P1-01 lands, `pip install -r requirements.txt` and `python -m pytest`.)

### F.1 Phase 1 order and parallel groups

| group | packages (parallel within a group) | starts after |
|---|---|---|
| 1A | P1-01 tooling, P1-02 test harness, P1-03 delete Saxo | now |
| 1B | P1-04 schema and baseline | 1A |
| 1C | P1-05 money and time, P1-07 auth backend | P1-04 |
| 1D | P1-06 ownership (after P1-05), P1-08 CLI (after P1-07), P1-09 production defaults (after P1-07), P1-10 frontend auth (after P1-07) | see each |
| 1E | P1-11 images, compose, backup, smoke | P1-08, P1-09, P1-10 |

Within 1D, P1-06 / P1-08 / P1-09 / P1-10 touch disjoint files and can run at
the same time once their single dependency is done.

---

#### P1-01 Tooling and lockfile

- Goal: uv, ruff, mypy, audits in CI; no behaviour change.
- Create: `backend/pyproject.toml`, `backend/uv.lock`, `.github/dependabot.yml`.
- Change: `.github/workflows/ci.yml` (jobs `backend-lint`, `backend-test`
  with `TEST_DATABASE_URL`, `backend-audit`, frontend `npm audit`),
  `backend/Dockerfile` (uv-based multi-stage, digests).
- Delete: `backend/requirements.txt`.
- Ruff per-file ignores for legacy modules as described in E.2; `ruff format`
  applied once to the whole backend in its own commit.
- Tests: none new; the existing suite must pass under `uv run pytest`.
- Proof: `cd backend && uv sync --frozen && uv run ruff check && uv run ruff format --check && uv run mypy app && uv run pytest -q`.
- Depends on: nothing. Files disjoint from P1-02 and P1-03 (P1-02 does not
  touch CI; P1-03 does not touch dependencies).

#### P1-02 Postgres test harness

- Goal: tests run against real Postgres as described in F.0.
- Create: `docker-compose.test.yml`, `backend/tests/fixtures/__init__.py`,
  `backend/tests/README.md` (how to run).
- Change: `backend/tests/conftest.py` (engine, db, user, client fixtures;
  `create_all` for now with a `TODO(P1-04)` marker the next package replaces
  with `alembic upgrade head`), `backend/pytest.ini` (add `markers = db`).
- Tests: `tests/test_harness.py::test_db_fixture_rolls_back` (row inserted in
  one test is gone in the next), `::test_commit_inside_test_is_rolled_back`,
  `::test_client_reaches_health`.
- Proof: `uv run pytest tests -q` (or `python -m pytest` before P1-01) with
  `TEST_DATABASE_URL` set; all existing tests pass on Postgres. Fix tests
  that relied on SQLite quirks (string ids for FKs to non-existent rows:
  create the referenced rows).
- Depends on: nothing.

#### P1-03 Delete Saxo

- Goal: no Saxo code, settings, routes, UI or tests remain.
- Delete: `backend/app/brokers/`, `backend/app/services/saxo_scheduler.py`,
  `backend/app/api/endpoints/brokers.py`, `backend/app/schemas/brokers.py`,
  `backend/tests/brokers/`, `frontend/src/app/settings/saxo/`,
  `frontend/src/components/saxo-section.tsx`,
  `frontend/src/components/saxo-reconnect-banner.tsx`.
- Change: `backend/app/main.py` (router, scheduler), `backend/app/services/settings.py`
  (all `saxo_*` keys), `backend/app/api/endpoints/user_settings.py`
  (saxo_environment check), `backend/app/api/endpoints/portfolio.py`
  (`live-prices` Saxo routing: Yahoo only), `backend/app/api/endpoints/docs.py`,
  `backend/app/services/docs_service.py`, `backend/app/core/config.py`
  (comments), `backend/tests/test_security_hardening.py` (line 85 uses
  `saxo_access_token`: use `mail`/`ai_api_key` instead),
  `backend/tests/api/test_portfolio_trade_currency.py` (docstring),
  `frontend/src/lib/api.ts`, `frontend/src/lib/types.ts`,
  `frontend/src/app/portfolio/page.tsx`, `frontend/src/app/settings/page.tsx`,
  `.env.example`, `README.md`, `docs/architecture.md`.
- Tests: `tests/test_no_saxo.py::test_no_saxo_routes` (no route path contains
  `saxo` or `brokers`), `::test_no_saxo_setting_keys`.
- Proof: `uv run pytest -q`; `grep -rni saxo backend/app frontend/src` is empty;
  `cd frontend && npx tsc --noEmit && npx eslint src && npm run build`.
- Depends on: nothing. The old migrations still mention Saxo; P1-04 deletes them.

#### P1-04 Schema and squashed baseline

- Goal: the models of section A and one baseline migration; existing code
  adapted mechanically, no new behaviour.
- Create: `backend/app/models/enums.py`, `models/agent_key.py`, `models/audit.py`,
  `models/ledger.py`, `models/categorization.py`, `models/planning.py`,
  `models/portfolio.py`, `models/jobs.py`, `backend/alembic/versions/0001_baseline.py`
  (hand-reviewed autogenerate, including partial and `NULLS NOT DISTINCT`
  indexes and CHECK constraints), `backend/tests/migrations/test_baseline.py`.
- Change: `models/user.py`, `models/account.py`, `models/settings.py`,
  `models/import_profile.py`, `models/watchlist.py`, `models/__init__.py`,
  `alembic/env.py` (`compare_type=True`), `backend/MIGRATIONS.md` (rewritten:
  one baseline, fresh databases only), `tests/conftest.py` (`alembic upgrade head`).
  Mechanical renames across services, endpoints, schemas and tests:

  | old | new |
  |---|---|
  | `Account.type` `credit_card`/`brokerage` | `Account.kind` `card`/`broker` |
  | `Account.balance`, `balance_date` | `opening_balance`, `opening_balance_date` (balance anchor endpoint writes these) |
  | `Account.settlement_patterns` | `settlement_match["patterns"]` |
  | `Transaction.viseca_transaction_id` | `external_ref` |
  | `"Pending"` merchant placeholder | `status = 'pending'` |
  | `models.stock`, `models.finance`, `models.merchant`, `models.sync` | new modules |
  | `SyncLog` | `JobRun` |
  | `User.api_key` | `AgentKey` (lookup in `get_user_by_api_key` moves to `agent_keys`, scope treated as `write` until P1-07) |
  | `CategorizationLog` | removed (callers stop writing it) |
  | `StockPosition.last_price` etc. | removed; valuation reads `quotes`, fallback live fetch |

- Delete: all 17 files in `backend/alembic/versions/`, `models/stock.py`,
  `models/finance.py`, `models/merchant.py`, `models/sync.py`.
- Tests: `test_baseline.py::test_upgrade_head_matches_models` (alembic
  `compare_metadata` returns no diff), `::test_downgrade_base_and_upgrade_again`,
  `tests/models/test_constraints.py::test_external_ref_unique_per_user_account_source`
  (same ref on two users allowed, same user twice rejected),
  `::test_user_settings_unique_key`, `::test_delete_user_cascades_everything`
  (insert one row in every user-owned table, delete user, all tables empty),
  `::test_category_name_unique_with_null_parent`,
  `::test_booked_requires_booking_date`, `::test_ingest_key_requires_source`.
- Proof: `uv run pytest tests -q`.
- Depends on: P1-01, P1-02, P1-03.

#### P1-05 Money and time everywhere

- Goal: no float money, no naive dates, no hardcoded CHF.
- Create: `backend/app/core/money.py`, `backend/app/core/clock.py`,
  `tests/core/test_money.py`, `tests/core/test_clock.py`,
  `tests/services/test_money_paths.py`.
- Change: all `app/services/*.py`, `app/schemas/*.py` and `app/api/endpoints/*.py`
  that compute or emit money (use `Decimal`, `MoneyIn`/`MoneyOut`), the 15
  `date.today()`/naive `datetime.now()` sites (`agent_finance_router.py`,
  `agent_portfolio_router.py` x2, `finance.py`, `portfolio_sharing.py`,
  `budget_service.py`, `camt053.py` x2, `gmail_poller.py`,
  `portfolio_service.py` x3, `stats_service.py` x3), every `"CHF"` literal
  outside `core/config.py` and `.env.example` (replace with account currency
  or `user.base_currency`); `settlement.ZERO_EPSILON` removed (exact zero).
  Remove the DTZ/TID per-file ignores from `pyproject.toml`.
  Excluded (owned by P1-07): `core/security.py`, `api/deps/auth.py`,
  `api/endpoints/auth.py`, `api/endpoints/user_settings.py`.
- Tests: `test_money.py::test_parse_swiss_formats` (`1'234.50`, `1 234,50`,
  `-12.00`, `(12.00)`, `CHF 3'500.00`), `::test_to_money_rejects_float`,
  `::test_round_half_up`, `::test_money_out_serializes_number`;
  `test_clock.py::test_today_uses_zurich_not_utc` (frozen UTC 23:30 on
  2026-03-31 -> Zurich 2026-04-01), `::test_local_date_from_mail_header`;
  `test_money_paths.py::test_sum_of_thirds_is_exact` (three 0.10 rows sum to 0.30 in stats),
  `::test_budget_period_uses_user_timezone`, `::test_no_chf_literal_in_app`
  (scans source for `"CHF"` outside allowed files).
- Proof: `uv run ruff check && uv run pytest tests -q`.
- Depends on: P1-04. Parallel with P1-07 (disjoint files as listed).

#### P1-06 Ownership checks

- Goal: every id from input is verified to belong to the caller (404, never 403).
- Create: `app/services/ownership.py` (`async def get_owned(db, model, user_id, obj_id) -> T`),
  `tests/api/test_ownership.py`.
- Change: `api/endpoints/csv_import.py` (`account_id` form field),
  `services/transaction_service.py` (create/update `account_id`,
  `category_id`), `services/budget_service.py` (`category_id`),
  `services/recurring_service.py` (`category_id`, `account_id`),
  `services/merchant_service.py` (`default_category_id`),
  `services/import_profile_service.py` (`account_id`), goals
  (`linked_account_id`), categories (`parent_id`), the agent routers' inline
  equivalents.
- Tests (each with a second user's object, assert 404 and no row changed):
  `test_import_into_foreign_account_404`, `test_create_txn_foreign_account_404`,
  `test_create_txn_foreign_category_404`, `test_update_txn_move_to_foreign_account_404`,
  `test_budget_foreign_category_404`, `test_recurring_foreign_category_404`,
  `test_merchant_foreign_default_category_404`, `test_profile_foreign_account_404`,
  `test_category_foreign_parent_404`, plus the existing `tests/api/test_agent_scoping.py`.
- Proof: `uv run pytest tests/api -q`.
- Depends on: P1-05 (same service files).

#### P1-07 Auth backend

- Goal: D.1 to D.6 and D.12 on the backend.
- Create: `core/passwords.py`, `core/tokens.py`, `core/totp.py`, `core/csrf.py`,
  `services/auth/{sessions,login,totp_setup,agent_keys,users}.py`,
  `services/audit.py`, `services/actor.py`, `api/endpoints/agent_keys.py`,
  `tests/auth/test_login.py`, `tests/auth/test_sessions.py`,
  `tests/auth/test_totp.py`, `tests/auth/test_agent_keys.py`, `tests/auth/test_csrf.py`.
- Change: `api/deps/auth.py` (`current_user` from cookie, `current_actor`,
  `require_key(scope)`, `require_ingest(source)`), `api/endpoints/auth.py`,
  `api/endpoints/user_settings.py` (remove `api_key` and regenerate route),
  `main.py` (routers, CSRF dependency on cookie-authenticated routers),
  `services/settings.py` only for the `api_key` removal.
- Delete: `core/security.py`; `PyJWT`, `passlib`, `bcrypt` from `pyproject.toml`.
- Tests:
  `test_login.py::test_login_sets_httponly_strict_cookie`, `::test_wrong_password_401_generic`,
  `::test_unknown_email_takes_comparable_time` (both paths call argon2 verify, asserted with a spy),
  `::test_lockout_after_five_failures`, `::test_locked_correct_password_still_401`,
  `::test_success_resets_counter`, `::test_rehash_on_login`;
  `test_sessions.py::test_token_stored_hashed`, `::test_logout_deletes_row`,
  `::test_token_version_bump_kills_sessions`, `::test_idle_expiry`, `::test_absolute_expiry`,
  `::test_mfa_pending_session_cannot_call_api`;
  `test_totp.py::test_totp_required_flow`, `::test_code_replay_rejected`,
  `::test_recovery_code_single_use`, `::test_totp_failures_count_toward_lockout`;
  `test_agent_keys.py::test_key_shown_once_stored_hashed`, `::test_read_key_cannot_write`,
  `::test_ingest_key_only_ingest`, `::test_revoked_and_expired_rejected`,
  `::test_key_cannot_manage_keys`;
  `test_csrf.py::test_post_without_origin_403`, `::test_post_foreign_origin_403`,
  `::test_post_same_origin_ok`, `::test_api_key_request_skips_origin_check`.
- Proof: `uv run pytest tests/auth -q && uv run pytest -q`.
- Depends on: P1-04. Parallel with P1-05.

#### P1-08 User lifecycle CLI

- Goal: D.10; `seed.py` gone.
- Create: `app/cli/__init__.py`, `app/cli/__main__.py`, `app/cli/users.py`,
  `app/cli/keys.py`, `app/cli/totp.py`, `app/cli/demo.py`, `app/cli/jobs.py`
  (stub until P2-05), `services/defaults.py` (from `seed_merchants.py`, plus
  default categories), `tests/cli/test_cli.py`.
- Change: `README.md` (setup: `docker compose exec api python -m app.cli create-user ...`).
- Delete: `backend/seed.py`, `backend/app/services/seed_merchants.py`,
  `backend/scripts/export_ai_archive.py`.
- Tests: `test_cli.py::test_create_user_seeds_defaults`,
  `::test_create_user_password_from_stdin_not_argv` (argv parser has no
  `--password`), `::test_delete_user_requires_confirmation`,
  `::test_delete_user_removes_classifier_files` (tmp `CLASSIFIER_MODEL_DIR`),
  `::test_reset_password_bumps_token_version_and_unlocks`,
  `::test_create_agent_key_prints_once`, `::test_demo_data_refuses_non_empty_user`,
  `::test_every_command_writes_audit`.
- Proof: `uv run pytest tests/cli -q`.
- Depends on: P1-07. `demo-data` in this package writes rows directly through
  services; P2-04 switches it to `ingest_statement_file`.

#### P1-09 Production defaults and API headers

- Goal: D.7, D.8, D.9 (backend part).
- Create: `core/headers.py`, `core/errors.py`, `tests/test_production_defaults.py`.
- Change: `core/config.py`, `core/database.py` (`SQL_ECHO`), `core/crypto.py`
  (no plaintext mode, validate key at startup), `main.py` (docs and openapi
  gating, CORS removal, headers middleware, error handlers),
  `services/settings.py` (registry `secret` flag, constant mask, placeholder
  means no change, `DELETE` route), `api/endpoints/user_settings.py`,
  `api/endpoints/docs.py` (requires key or session), `.env.example`.
- Tests: `test_default_environment_is_production`, `::test_openapi_404_in_production`,
  `::test_docs_open_in_development`, `::test_startup_fails_without_encryption_key`,
  `::test_startup_fails_with_invalid_fernet_key`, `::test_sql_echo_refused_in_production`,
  `::test_secret_never_returned` (set a secret, GET returns `"********"` only),
  `::test_put_placeholder_keeps_secret`, `::test_api_security_headers_present`,
  `::test_cookie_secure_false_refused_in_production`. Remove
  `tests/test_security_hardening.py::test_no_key_means_plaintext` (behaviour removed).
- Proof: `uv run pytest tests/test_production_defaults.py tests/test_security_hardening.py -q`.
- Depends on: P1-07 (`user_settings.py`, `main.py`).

#### P1-10 Frontend auth adaptation and CSP

- Goal: the existing frontend works with cookie sessions and TOTP; CSP set.
- Change:
  - `frontend/src/lib/auth.tsx`: drop localStorage and the JS cookie;
    `isAuthenticated` from `api.me()` (react-query `["me"]`); `login()`
    returns `"ok" | "totp_required"`; add `verifyTotp(code)`; `logout()` calls
    `api.logout()` then routes to `/login`.
  - `frontend/src/lib/api.ts`: remove every `localStorage.getItem("token")`
    and `Authorization` header (in `request()`, `importFile`, `csvPreview`,
    `csvMappedImport`); 401 handler only redirects to `/login?next=...`; add
    `me`, `logout`, `totp`; change the `login` return type; remove
    `regenerateApiKey`.
  - `frontend/src/middleware.ts`: check `__Host-fp_session` or `fp_session`
    presence; build the nonce CSP and headers of D.9; keep the public paths.
  - `frontend/src/app/api/[...path]/route.ts`: forward `cookie`, `origin`,
    `sec-fetch-site`, `user-agent`, `x-request-id`, `x-api-key`; stop
    forwarding `authorization`; `redirect: "manual"`; return the body as
    `arrayBuffer`; copy every `Set-Cookie` (`res.headers.getSetCookie()`)
    and the allowlist `content-type`, `content-disposition`, `cache-control`,
    `retry-after`, `x-request-id`.
  - `frontend/src/app/login/page.tsx`: TOTP step (one input, also accepts a
    recovery code); on load call `api.me()` and redirect to `next` when signed in.
  - `frontend/src/app/settings/page.tsx`: remove the API key block (lines
    using `s.api_key`, `regenerateApiKey`); add a one-line hint that agent
    keys are created with the CLI.
  - `frontend/src/app/healthz/route.ts`: new, returns `ok`.
- Tests: frontend has no test runner today; acceptance is
  `npx tsc --noEmit && npx eslint src && npm run build` plus
  `backend/tests/api/test_proxy_contract.py::test_login_sets_cookie_via_backend`
  and the smoke script in P1-11 (login through the proxy, `me` with cookie,
  CSP header present, no `token` in localStorage is implied by the code).
- Note: Next 16 deprecates `middleware.ts` in favour of `proxy.ts`. If the
  build warns, rename the file and export `proxy`; behaviour is the same.
- Depends on: P1-07.

#### P1-11 Images, compose, backups, smoke test

- Goal: E.4 and the CI `smoke` job.
- Create: `backend/docker/entrypoint.sh`, `backup/Dockerfile`, `backup/pg_backup.sh`,
  `backup/README.md`, `scripts/smoke.sh`, `backend/tests/fixtures/camt053/minimal.xml`
  (synthetic, balanced).
- Change: `frontend/next.config.ts` (`output: "standalone"`, `poweredByHeader: false`),
  `frontend/Dockerfile`, `backend/Dockerfile` (entrypoint, healthcheck),
  `docker-compose.yml`, `.env.example` (all new variables with generic values
  and generation commands), `.github/workflows/ci.yml` (`smoke` job),
  `README.md` (install, backup opt-in, restore).
- Tests: `scripts/smoke.sh` as described in E.3; `backup/pg_backup.sh` has a
  `--self-test` mode run in CI: dump, encrypt to a throwaway age key,
  decrypt, `pg_restore --list` succeeds, retention deletes the oldest file of
  a synthetic set.
- Proof: CI `smoke` job green; locally `bash scripts/smoke.sh`.
- Depends on: P1-08, P1-09, P1-10. Until P2-04 lands, the smoke upload goes
  through the existing `/api/import/csv`.

### F.2 Phase 2 order and parallel groups

| group | packages | starts after |
|---|---|---|
| 2A | P2-01 statement connectors, P2-02 matching engine, P2-03 portfolio split | Phase 1 |
| 2B | P2-04 statement pipeline and reconciliation, P2-05 jobs runner | P2-04 after P2-01 + P2-02; P2-05 after P2-03 |
| 2C | P2-06 card settlement, P2-07 live notification ingest | P2-04 |
| 2D | P2-08 mail reader, P2-09 agent API | P2-08 after P2-05 + P2-07; P2-09 after P2-06 + P2-07 |

---

#### P2-01 Statement connectors (pure)

- Goal: C.2 contract and all statement parsers, no DB.
- Create: `app/connectors/{__init__,base,registry,valiant_camt053,valiant_csv,viseca_csv,generic_csv,postfinance_csv,postfinance_pdf}.py`,
  synthetic fixtures under `tests/fixtures/{camt053,viseca,valiant,postfinance,generic}/`
  (never real data; `tests/fixtures/private/` gitignored for local real files),
  `tests/connectors/test_*.py`.
- Port logic from `services/camt053.py`, `services/csv_import.py`
  (`parse_valiant_csv`, `parse_viseca_csv`, `parse_postfinance_csv`,
  `detect_format`), `services/mapped_import.py`, `services/pdf_import.py`;
  the old modules stay until P2-04 deletes them.
- camt.053 additions: IBAN, currency, `Stmt/Id`, `ElctrncSeqNb`, `FrToDt`,
  `OPBD`/`PRCD`/`CLBD` balances with sign, several `Stmt` per file, per-detail
  `external_ref`, `Decimal` amounts, no `date.today()` fallback (missing
  booking date is a `ParseError`).
- Viseca CSV additions: card last4 if present, `hint_kind = settlement` for
  payment rows, fee and interest rows as `regular` with merchant
  "Viseca fee"/"Viseca interest", `state` kept.
- Tests: `test_camt053.py::test_balances_and_period`, `::test_multiple_statements_in_file`,
  `::test_txdtls_get_distinct_refs`, `::test_notprovided_ref_is_none`,
  `::test_entity_bomb_rejected`, `::test_missing_booking_date_is_parse_error`,
  `::test_amounts_are_decimal`; `test_viseca_csv.py::test_purchase_negative`,
  `::test_payment_row_hint_settlement`, `::test_foreign_currency_original_amount`,
  `::test_pending_states_skipped`; `test_registry.py::test_sniff_picks_connector`,
  `::test_disabled_connector_hidden`; `test_generic_csv.py::test_mapping_roundtrip`;
  `test_postfinance.py::test_pdf_and_csv_parse` (existing fixtures adapted).
- Proof: `uv run pytest tests/connectors -q` (no database needed).
- Depends on: Phase 1. Parallel with P2-02, P2-03.

#### P2-02 Matching engine (pure core)

- Goal: B.2 to B.4 scoring and assignment as pure functions.
- Create: `app/ingest/matching.py` (pure: `MatchPolicy`, `PendingView`,
  `score()`, `assign()`), `app/ingest/normalize.py` (`NormalizedLine`,
  `dedup_key()`), `tests/ingest/test_matching_pure.py`, `tests/ingest/test_dedup_key.py`.
- Tests: `test_exact_amount_same_day_matches`, `test_outside_window_no_match`,
  `test_card_tolerance_requires_merchant`, `test_foreign_amount_matches_original`,
  `test_two_identical_payments_pair_one_to_one`, `test_assignment_is_deterministic`
  (shuffle input 100 times, same result), `test_ambiguous_with_user_edits_flags_review`,
  `test_interchangeable_ambiguity_not_flagged`, `test_sign_mismatch_never_matches`;
  `test_dedup_key.py::test_occurrence_keeps_identical_lines_apart`,
  `::test_overlapping_statement_reproduces_keys`.
- Proof: `uv run pytest tests/ingest/test_matching_pure.py tests/ingest/test_dedup_key.py -q`.
- Depends on: Phase 1. Parallel with P2-01, P2-03 (disjoint files).

#### P2-03 Portfolio service split

- Goal: break up `services/portfolio_service.py` (948 lines) without
  behaviour change; no snapshot writes on read.
- Create: `services/portfolio/{__init__,positions,trades,valuation,timeline,snapshots,sharing}.py`,
  `services/market/{__init__,prices,currency,classification,watchlist}.py`.
- Change: `api/endpoints/portfolio.py`, `portfolio_sharing.py`, `dashboard.py`,
  `watchlist.py`, `stats_service.py` imports; agent portfolio router imports.
- Delete: `services/portfolio_service.py`, `services/prices.py`,
  `services/currency.py`, `services/classification.py`, `services/watchlist_service.py`.
- `prices.get_quotes_batch` becomes concurrent (`asyncio.gather`, semaphore 4,
  shared client) and reads/writes `quotes`.
- Tests: existing `tests/services/test_portfolio_service.py` moved to
  `tests/services/portfolio/` and green; new
  `test_quotes.py::test_batch_is_concurrent` (respx with delays: total time
  below sum), `::test_quote_cache_survives_restart` (row in `quotes` used
  without HTTP), `test_valuation.py::test_get_portfolio_writes_no_snapshot`.
- Proof: `uv run pytest tests/services/portfolio tests/api -q`.
- Depends on: Phase 1.

#### P2-04 Statement pipeline and reconciliation

- Goal: C.3 and B.3, B.7 for statements; the import endpoint uses it.
- Create: `app/ingest/{pipeline,batches,routing,dedup,apply,categorize_step,reconcile,expire}.py`,
  `services/categorization.py`, `services/ai_categorize.py`, `services/rules.py`,
  `services/review.py` (queue: batches with mismatch/gap, needs_review rows,
  unrouted notifications; reminders come in P2-09),
  `api/endpoints/imports.py` (`POST /api/imports` multipart, `GET /api/imports`,
  `GET /api/imports/{id}`), `api/endpoints/review.py` (`GET /api/review`),
  `api/endpoints/connectors.py` (`GET /api/connectors`),
  `tests/ingest/test_pipeline.py`, `tests/ingest/test_reconcile.py`.
- Change: `api/endpoints/csv_import.py` (`/api/import/csv` and
  `/csv/mapped` call `ingest_statement_file`; response keeps the old keys
  `format, imported, skipped, categorized, uncategorized, pruned, total_rows,
  log, settlements` for the current UI), `services/stats.py` (exclude by
  `kind <> 'regular'` and `status <> 'void'` instead of the "Transfer"
  category name), `services/accounts.py` (balances per A.2),
  `app/cli/demo.py` (synthetic files through the pipeline).
- Delete: `services/csv_import.py`, `services/camt053.py`,
  `services/mapped_import.py`, `services/pdf_import.py`, `services/categorize.py`,
  `services/settlement.py` (settlement is off between P2-04 and P2-06; the
  old auto-reset is not kept).
- Tests: `test_pipeline.py::test_same_file_twice_is_idempotent`,
  `::test_overlapping_statement_no_duplicates`, `::test_pending_merged_in_place_keeps_id_notes_user_category`,
  `::test_identical_payments_both_kept`, `::test_one_bad_statement_does_not_discard_others`,
  `::test_routes_by_iban_and_autocreates_account`, `::test_explicit_foreign_account_404`,
  `::test_balanced_statement_voids_unmatched_pending`,
  `::test_mismatch_statement_keeps_pending_and_flags_review`,
  `::test_classifier_training_enqueued_not_inline`;
  `test_reconcile.py::test_internal_sum_mismatch_rejected`, `::test_gap_detected`,
  `::test_continuity_balanced_sets_reconciled_through`,
  `::test_ledger_diff_after_manual_delete`.
- Proof: `uv run pytest tests/ingest tests/api -q`.
- Depends on: P2-01, P2-02.

#### P2-05 Jobs runner

- Goal: C.5 runner, `job_runs`, snapshot and quote jobs, backup check.
- Create: `app/jobs/{runner,registry,snapshots,quotes,classifier_train,session_cleanup,raw_purge,backup_check}.py`,
  `tests/jobs/test_runner.py`, `tests/jobs/test_snapshots.py`.
- Change: `main.py` lifespan (start runner when `JOBS_ENABLED`),
  `app/cli/jobs.py` (`run-job`), `api/endpoints/health.py` (`/health` stays
  minimal; `/health/ready` adds DB, migration head, runner heartbeat, backup
  freshness), `api/endpoints/sync.py` (`/api/sync/status` reads `job_runs`).
- Tests: `test_runner.py::test_only_one_runner_holds_lock` (two runners, one
  runs), `::test_failing_job_does_not_stop_loop`, `::test_timeout_marks_failed`,
  `::test_daily_at_uses_app_timezone`, `::test_job_run_rows_have_no_amounts`;
  `test_snapshots.py::test_daily_snapshot_upserts_one_row_per_day`.
- Proof: `uv run pytest tests/jobs -q`.
- Depends on: P2-03 (snapshots use `services/portfolio/valuation.py`).
  Parallel with P2-04.

#### P2-06 Card settlement

- Goal: B.6; card owed balance; bill check.
- Create: `app/ingest/settle.py`, `services/card_statements.py`,
  `api/endpoints/cards.py` (`GET /api/cards/{id}/statements`,
  `POST /api/cards/statements/{id}/resolve`), `tests/ingest/test_settle.py`.
- Change: `ingest/pipeline.py` (call `settle.run`; re-run mismatched bills
  after card imports), `services/accounts.py` (card owed, settlement account
  setting), `api/endpoints/dashboard.py` (`/accounts/credit-cards` and
  `/settlement-patterns` map onto `settlement_match` for the current UI),
  `services/review.py` (mismatch items).
- Tests: `test_bill_marked_settlement_not_spending` (monthly stats unchanged
  by the bill), `test_purchase_counts_on_purchase_date`,
  `test_derived_leg_keeps_owed_correct_before_csv`,
  `test_real_payment_row_merges_into_derived_leg`,
  `test_prefix_sum_matches_exact_bill`, `test_refund_pair_stays_together`,
  `test_mismatch_when_csv_missing_then_matched_after_import`,
  `test_two_cards_same_pattern_flags_review`, `test_reimport_creates_no_second_bill`.
- Proof: `uv run pytest tests/ingest/test_settle.py -q`.
- Depends on: P2-04. Parallel with P2-07 (P2-06 owns `pipeline.py` edits;
  P2-07 does not touch it).

#### P2-07 Live notification ingest

- Goal: B.4, B.5, D.11; Valiant and Viseca live parsers.
- Create: `app/connectors/valiant_mail.py` (from `gmail_poller.parse_valiant_email`,
  Decimal, account label, balance), `app/connectors/viseca_notification.py`
  (mail and push parsers; patterns from owner-provided redacted samples,
  see G), `app/ingest/live.py`, `app/jobs/pending_expiry.py`,
  `api/endpoints/ingest.py`, `tests/connectors/test_valiant_mail.py`,
  `tests/connectors/test_viseca_notification.py`, `tests/ingest/test_live.py`,
  `tests/api/test_ingest_endpoint.py`.
- Change: `app/jobs/registry.py` (add `pending_expiry`), `services/review.py`
  (unrouted, unparsed, balance-observation differences), `main.py` (router).
- Tests: `test_live.py::test_same_event_twice_is_noop`,
  `::test_routes_by_label_with_two_bank_accounts`, `::test_unrouted_goes_to_review`,
  `::test_event_after_booking_links_not_duplicates`,
  `::test_mail_and_push_for_same_purchase_link_once`,
  `::test_pending_date_is_local_date`, `::test_balance_after_mismatch_raises_review`,
  `::test_ttl_voids_and_late_statement_revives`;
  `test_ingest_endpoint.py::test_requires_ingest_key`, `::test_write_key_rejected`,
  `::test_wrong_source_rejected`, `::test_old_posted_at_422`, `::test_oversize_413`,
  `::test_unparsed_stored_encrypted_202`, `::test_rate_limited`.
- Proof: `uv run pytest tests/connectors tests/ingest/test_live.py tests/api/test_ingest_endpoint.py -q`.
- Depends on: P2-04. Parallel with P2-06.

#### P2-08 Mail reader

- Goal: IMAP polling off the event loop, several senders and parsers.
- Create: `app/mail/{__init__,imap_client,dkim,reader}.py`, `app/jobs/mail_poll.py`,
  `tests/mail/test_reader.py`, `tests/mail/test_dkim.py` (moved from
  `tests/test_security_findings.py` DKIM tests).
- `imap_client.fetch_new(cfg, cursor) -> FetchResult` is synchronous, called
  with `asyncio.to_thread`, 30 s socket timeout, `UID SEARCH` per enabled
  connector sender, handles `UIDVALIDITY` change by re-scanning
  `SINCE today-14d`. `reader.poll_mailbox(db, user)` verifies DKIM
  (`mail_trusted_authserv`, default derived for Gmail), picks the connector by
  sender, calls `ingest_live_event`, commits per message, advances the cursor
  only past processed messages.
- Change: `services/settings.py` (mail keys of D.8, group key `gmail`),
  `api/endpoints/sync.py` (`POST /api/sync/gmail` runs `mail_poll` for the
  caller and returns the old response shape), `app/jobs/registry.py`.
- Delete: `services/gmail_poller.py`, `services/gmail_scheduler.py`.
- Tests: `test_reader.py::test_imap_runs_in_thread` (patched `to_thread`
  asserted), `::test_two_senders_two_connectors`, `::test_unverified_dkim_skipped_cursor_advances`,
  `::test_failure_mid_batch_keeps_earlier_messages`, `::test_uidvalidity_change_rescans_without_duplicates`,
  `::test_no_amounts_in_logs`; DKIM tests as today.
- Proof: `uv run pytest tests/mail -q`.
- Depends on: P2-05, P2-07. Parallel with P2-09.

#### P2-09 Agent API on the shared service layer

- Goal: thin agent routers, scopes, audit, review and reminders.
- Create: `api/endpoints/agent/{__init__,summary,transactions,categories,rules,review,accounts,cards,imports,planning,portfolio}.py`,
  `services/goals.py` (logic moved out of `agent_portfolio_router.py` and
  `finance.py`), review additions in `services/review.py`
  (`monthly_review(db, user_id, month) -> MonthlyReview`: totals by category,
  top merchants, budget status, uncategorized count, unreconciled accounts,
  open card owed, bill checks; `statement_reminders(db, user_id, today) -> list[Reminder]`:
  every account with an enabled statement connector whose
  `reconciled_through` is before the last day of the previous month once
  `today.day >= statement_reminder_day` (setting, default 5)),
  `tests/architecture/test_layering.py`, `tests/api/agent/test_*.py`.
- Endpoints (all `/api/agent`, read unless marked W): `GET summary`,
  `GET transactions`, `PATCH transactions/{id}` W, `POST transactions` W
  (manual cash entry), `POST transactions/categorize` W (bulk, with rule
  creation option), `GET categories`, `GET|POST|PATCH|DELETE rules` (W for
  writes), `GET review`, `POST review/{item_id}/resolve` W,
  `GET monthly-review?month=YYYY-MM`, `GET reminders`, `GET accounts`,
  `GET cards/statements`, `POST imports` W, `GET imports/{id}`,
  `GET budgets|goals|recurring`, `GET portfolio`, `GET watchlist`.
- Every W service call passes `Actor(kind='agent', agent_key_id=...)`;
  `services/audit.record` stores before/after of changed fields.
- Change: `main.py`, `services/docs.py` (agent docs generated from the new
  routers), UI routers refactored to call the same services where they still
  hold logic (`finance.py`, `transactions.py`, `dashboard.py`).
- Delete: `api/endpoints/agent.py`, `agent_finance_router.py`,
  `agent_portfolio_router.py`; their tests move to `tests/api/agent/`.
- Tests: `test_layering.py::test_no_sql_in_routers`,
  `::test_services_do_not_import_api`; `tests/api/agent/test_scopes.py::test_read_key_gets_403_on_write`
  (403 here is correct: the key is valid but under-scoped),
  `::test_agent_write_creates_audit_row_with_diff`,
  `::test_agent_cannot_reach_settings_or_keys`;
  `test_review.py::test_monthly_review_excludes_settlements`,
  `::test_reminder_when_statement_missing`, `::test_no_reminder_after_import`;
  `test_parity.py::test_ui_and_agent_transaction_list_identical` (same filter,
  same ids).
- Proof: `uv run pytest tests/api tests/architecture -q`.
- Depends on: P2-06, P2-07. Parallel with P2-08.

### F.3 Definition of done for every package

- Its proof command passes, and the full suite `uv run pytest -q` passes.
- `uv run ruff check`, `uv run mypy app` clean.
- No real financial data in fixtures, logs or test names.
- Docs touched by the change updated (`README.md`, `docs/architecture.md`,
  `backend/MIGRATIONS.md`).

---

## G. Risks and open questions

### Questions for the owner

1. **Viseca live feed.** Does Viseca send an e-mail per card purchase for your
   card? If not, which Android forwarder app will post the "one" app push
   (it must support a custom header and JSON body)? Redacted samples of 3 to
   5 notifications are needed to write the parser.
2. **Card bill payment.** Is the Viseca bill always paid in full, by LSV or
   eBill direct debit from Valiant? Partial payments or carried balances make
   the exact bill check fail by design and need a different rule.
3. **Sample exports.** Redacted Valiant camt.053, Valiant mail, and Viseca
   CSV samples (amounts and names replaced) to build synthetic fixtures. Do
   you have more than one Valiant account (for example savings) that the mails
   distinguish by name?
4. **Mailbox access.** IMAP with a Gmail app password, or a dedicated mailbox
   that receives forwarded bank mails? App passwords need Google 2-Step
   Verification and may be retired by Google.
5. **Exposure.** Should the app stay reachable through the tunnel (needed for
   the phone forwarder away from home), and do you want Cloudflare Access in
   front of the UI paths while `/api/ingest/*` stays key-only?
6. **In-app AI categorization.** Keep the bring-your-own-key AI categorizer
   (off by default), or remove it since your assistant categorizes through the
   agent API?
7. **Features to keep.** Milestones, watchlist, public portfolio sharing,
   PostFinance and legacy Valiant CSV parsers: keep all, or drop some?
8. **Backups.** Retention numbers (14 daily, 8 weekly, 12 monthly proposed),
   the target path (owner override), and who holds the age private key.

### Risks

| risk | mitigation |
|---|---|
| Money as JSON numbers in Phase 1 can show float artefacts in the old UI | arithmetic is Decimal server-side; serialization only; PWA API switches to strings |
| Postgres-only tests need Docker (or any Postgres) locally | `docker-compose.test.yml`, clear fixture error, pure tests need nothing |
| Per-account lockout lets anyone who knows the email delay the owner's new logins | existing sessions unaffected, short exponential lock, CLI unlock, optional Cloudflare Access |
| `SameSite=Strict` and `Secure` break plain `http://` LAN access and first navigation from external links | `COOKIE_SECURE=false` only in development; login page bounces back when `me` succeeds |
| Parsers are built from synthetic fixtures until real samples exist | parsers fail loudly (`unparsed` stored for review), never guess |
| Viseca CSV columns are taken from the current parser (`TransactionId`, `Date`, `Amount`, `StateType`...) and may change | connector-level tests, `ParseError` on unknown headers |
| Matching thresholds (windows, tolerance) are first guesses | thresholds live in `MATCH_POLICY` per connector, review queue shows every uncertain merge |
| One uvicorn worker is required (in-memory rate limiter) | pinned in the entrypoint; advisory lock protects jobs anyway |
| Next 16 deprecates `middleware.ts` | rename to `proxy.ts` if the build warns (P1-10) |

## H. Backlog found during the build

Defects noticed by builders and reviewers that no package owns yet. Each needs a test and a fix
before release.

| found in | defect |
|---|---|
| P2-03 (fixed in P3-01) | `classification._fetch_quote_type_from_yahoo` builds the URL from an unvalidated symbol; prices validates tickers, this does not |
| P2-03 (fixed in P3-01) | `update_trade` and `delete_trade` do not adjust positions or cash |
| P2-03 (fixed in P3-01) | `store_quote` keeps the change in major units next to a raw pence price for GBp quotes |
| P2-03 (fixed in P3-01) | `get_cash_position` looks up CASH by user and symbol only, not by account |
| P2-03 (fixed in P3-01) | timeline: FX uses today's rate for all history; per-date trade scan is quadratic |
| P2-03 (fixed in P3-01) | `watchlist.list_watchlist` fetches quotes one at a time instead of the batch |
| P2-03 (fixed in P3-01) | a cash deposit stores the raw currency string without normalizing it |
| P2-02 | the occurrence counter is per statement: identical same-day payments split across two overlapping statements collapse into one (P2-04 must count existing ledger keys) |
| P1-09 | the outbound URL guard resolves DNS once; pinning the resolved address needs every caller changed |
| P1-07 | the lockout's last-failure time is read from the newest failure row in the audit log; pruning the audit log would change lockout behaviour |
| P2-09 (trade edit and delete fixed in P6-01) | writes for budgets, goals, milestones, recurring, merchants and watchlist have no dashboard (session) route for some and no agent route for any: decide which of the others the agent gets back. Session routes for trade edit and delete now exist: `PATCH` and `DELETE /api/dashboard/portfolio/trades/{id}` |
| P2-09 | statement reminders skip accounts without an institution (generic CSV accounts); review sums add mixed-currency amounts as stored |
| P6-01 (fixed in P6-06) | the holding card series read the price feed live and the database kept no price history: fixed by the `daily_closes` table, filled by the quotes job and backfilled on first use; `GET /chart/{ticker}` and the public share chart still read the feed live |
| P6-01 | month tile, statistics and net worth add amounts of different currencies as stored (like the rest of the stats code); a user with accounts in several currencies needs conversion at the date of each row |
| P6-01 | `yearly_stats.net_worth_history` is the portfolio snapshots only, not net worth; the new `GET /api/dashboard/stats/net-worth` is the real series |
| P6-06 (fixed) | the demo portfolio used real tickers, so the live feed replaced the demo quotes (AAPL showed 4'446 CHF against a 2'891 USD demo price): demo symbols are now invented, unlisted and classified `private`, with stored quotes and synthetic daily closes |
| P6-06 (fixed) | `value-timeline` subtracted every buy from cash even when the trade was booked without a cash effect, so without deposits the value history was holdings minus purchases (about 5'800 against a 14'978 total) and `cost` was 0: cash now moves by `cash_amount` only, `cost` includes trades booked without cash, and the page line ends on the live total |
| P6-06 (fixed) | "Return on cost" subtracted the cost of the holdings from a value that included cash |
| P6-06 (fixed in P6-08) | stale split: a statement merge that changes a split transaction's amount leaves its allocations unchanged: the parts are now scaled proportionally (cent remainder on the largest part) and the row is flagged `split_rescaled` for review; bulk re-categorise skips split transactions and reports how many |
| P6-06 | the timeline and snapshot FX use the day's historical rate while the page uses the spot rate, so the last timeline point can differ from the page total by a few centimes (the page replaces it with the live total); `GET /chart/{ticker}`, the public share routes and `yearly_stats.net_worth_history` are unchanged |
| P6-06 | the month tile and cashflow need no split change (the sum is unchanged); the agent API has no split tools and no budget update |
| P6-07 (fixed) | no way to change the password, regenerate recovery codes or move money between own accounts from the browser; all three now exist (`POST /api/auth/password`, `POST /api/auth/recovery-codes`, `POST`/`DELETE /api/transfers`) |
| P6-07 (verified) | the PWA share target works end to end in Chromium with the service worker active: POST /share-target, 303 to /share, hand-over to /import?shared=1 with the file preselected, preview and import; no code change was needed. Without the worker only the file name arrives and the file must be chosen again |
| P6-07 (fixed in P6-08) | a manual transfer on a bank account was not matched against the statement that later lists the same move: a booked manual transfer leg with the line's amount and a date within 3 days now takes the statement facts instead of a second row being inserted |
| P6-07 | `DELETE /api/dashboard/transactions/{id}` on one leg of a manual transfer voids only that leg; only `DELETE /api/transfers/{id}` removes both |
| P6-07 | changing the password does not revoke agent keys (sign out everywhere offers that); the transfer Idempotency-Key lives in the legs' `external_ref`, so it is freed when the transfer is undone |
| P6-07 (fixed in P6-08) | the password change kept the old session token: it now rotates to a new token and the cookie is replaced |
| P6-08 (money review, fixed) | safe to spend went negative between payday and month end: spent covered the calendar month but still-due the pay period; both use the pay period now (`period_start`, `spent_period`), the tile labels it "Spent since payday" |
| P6-08 (money review, fixed) | `GET /api/dashboard/month-summary` answered 500 (ValueError) on the Saturday before a weekend-moved payday on the 1st; the next payday is searched over the months around today |
| P6-08 (money review, fixed) | the transfer-category exclusion looked at the parent only: it now applies to the line category (split part or parent) in every query that joins splits, and the totals (month, year, cashflow, spent between, merchants, accounts) sum the same lines as the category view |
| P6-08 (money review, fixed) | holding charts were never backfilled once a quote row existed, and a weekend quote was dated by fetch time: backfill by range start with a per-symbol `backfilled_at`, sparse series fall back to the feed, closes are dated by the market time and the feed overwrites quote rows of past days |
| P6-08 (money review, fixed) | the headline total return counted outside-funded buys as profit: the API returns `invested` and the page uses it |
| P6-08 (money review, fixed) | the budget suggestion could pick the overall budget: only category budgets take part |
| P6-08 (money review, fixed) | the cost basis of a foreign holding used today's rate: it is the base-currency cost of the buys now, with price and currency effect shown on the holding card |
| P6-08 (money review, fixed) | a recurring item booked early was counted again as still due; moving budget amounts took two requests (a failure between them lost money): `POST /api/dashboard/budgets/move` does both in one transaction; `holding_colors` assignment raced (insert ON CONFLICT DO NOTHING and reread) and never reused the hues of sold symbols |
| P6-08 (security review, fixed) | a shared file was previewed on arrival (a lure): the import screen now asks first; the share stash is cleared on logout and after an hour; the web proxy now forwards `Idempotency-Key`; category icon and color are bounded |
| P6-08 | `GET /api/dashboard/stats/net-worth` and the other stats still add amounts of different currencies as stored (see P6-01); the review's multi-currency net worth case is not part of this package |

### H.1 Release review (2026-12-01)

Every row above without "fixed" or "verified" was reviewed before the first deployment. Each is
either already resolved by later work or accepted for this release, with the reason:

| row | decision |
|---|---|
| P2-02 occurrence counter | resolved: `ingest/dedup.py` aligns the per-statement occurrence with the keys already in the ledger (positional alignment and statement handoff), so overlapping statements reproduce the same keys |
| P1-07 lockout read from the audit log | resolved: the lockout reads its own `login_failures` table (`services/auth/login.py`); pruning the audit log does not change it |
| P1-09 URL guard resolves DNS once | accepted: the guard checks every resolved address before connecting; the only callers are user-set AI and mail hosts, and `ALLOWED_PRIVATE_HOSTS` stays empty. A DNS rebinding attack needs the account owner to enter a hostile URL |
| P2-09 writes without routes | accepted: feature gaps, not defects; the agent gets more write tools only on request |
| P2-09 reminders and review sums | accepted: generic CSV accounts have no statement rhythm to remind about; see the currency row below |
| P6-01, P6-08 mixed currencies in stats | accepted: a single-currency (CHF) household is the supported case for this release; conversion at the row date is backlog |
| P6-01 `yearly_stats.net_worth_history` | accepted: the page uses `GET /api/dashboard/stats/net-worth`; the old field stays for compatibility |
| P6-06 timeline versus spot FX | accepted: a few centimes on the last point, which the page replaces with the live total |
| P6-06 no split change for month tile, no agent split tools | accepted: the sums are unchanged; split tools are backlog |
| P6-07 deleting one leg of a transfer | accepted: documented behaviour; the transfer route removes both legs |
| P6-07 password change keeps agent keys | accepted: agent keys are separate credentials with their own revoke; "sign out everywhere" offers revoking them |
| release security review: unknown ingest keys were not throttled | fixed: `ingest_ip_gate` limits each client address to 120 requests a minute on the ingest route before the key lookup |
| release security review: share token, ticker and symbol were put into fetch paths unencoded | fixed: `lib/api.ts` encodes them |
| release security review: another site can POST a file to `/share-target` while the owner's worker is active | accepted: nothing is imported until the owner confirms on `/share` and checks the preview; a referrer check would not help because the posting page can suppress the referrer |
| release security review: a stolen phone ingest key can flood notifications (60 a minute) and its merchant text reaches the agent | accepted for now: the key lives only on the owner's phone and can be revoked in Settings; a daily cap per key and marking merchant text as untrusted in the MCP output are backlog |
