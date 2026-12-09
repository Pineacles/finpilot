# Data export

You can take your data out of FinPilot in two ways. Both work only for the signed-in user, need
the browser session (agent keys are refused), are written to the audit log and are rate limited.

In the app: **Transactions > Export** downloads the rows the list shows right now, and
**Settings > Your data > Download all my data** downloads the full archive.

## Transactions as CSV

`GET /api/export/transactions.csv`

The query parameters are the filters of the transactions list: `from_date`, `to_date`
(`YYYY-MM-DD`), `account_id`, `category_id` (with `include_children=true` for the sub-categories),
`merchant`, `search`, `status` (`pending`, `booked`, `void`), `uncategorized`, `transfers`,
`needs_review`, `spending_only`. Without filters every non-void transaction is exported. Add
`bom=true` for a UTF-8 byte order mark, which makes Excel read non-ASCII text correctly.

The file is UTF-8, comma separated, `\r\n` line ends, rows sorted by date and then id (oldest
first). Limit: 30 requests per hour.

| Column | Meaning |
|---|---|
| `id` | Transaction id (UUID). Stable. |
| `date` | Transaction date, `YYYY-MM-DD`. |
| `booking_date` | Date the bank booked it, empty while pending. |
| `account` | Account name. |
| `amount` | Signed decimal with a dot, two decimals. Money out is negative. |
| `currency` | ISO 4217 code of the amount. |
| `merchant` | Cleaned merchant name. |
| `description` | Text the bank sent. |
| `category` | Category name, empty when uncategorized. |
| `kind` | `regular`, `transfer`, `settlement` or `adjustment`. |
| `status` | `pending`, `booked` or `void`. |
| `notes` | Your own note. |
| `source` | Where the row came from (`manual`, `csv`, an importer name, or `derived`). |

FinPilot has no tags, so there is no tag column. Text cells that begin with `=`, `+`, `-`, `@`,
a tab or a carriage return get a leading apostrophe, so a spreadsheet program does not run them as
a formula. Amounts and dates are never changed.

## Everything as a ZIP

`GET /api/export/all.zip` (6 requests per hour)

The archive is streamed, so a large ledger does not have to fit in memory. It holds one JSON array
per table, UTF-8, one object per line:

`accounts`, `balance_observations`, `categories`, `merchants`, `rules`, `transactions`,
`transaction_splits`, `card_statements`, `budgets`, `savings_goals`, `milestones`,
`recurring_expenses`, `subscription_states`, `qr_bills`, `trips`, `stock_positions`, `stock_transactions` (each as `<name>.json`),
`settings.json` and `manifest.json`.

- Money is a decimal string with a dot (`"-12.50"`), dates are ISO 8601, timestamps carry their
  UTC offset. Ids are UUIDs and references use the same names as the database (`account_id`,
  `category_id`).
- Transactions have an extra `derived` field. `true` marks the card-side stand-in the app creates
  for a bill payment (source `derived`); it did not come from a bank.
- `settings.json` lists `{key, value, updated_at}` for settings that are not secret. Saved
  passwords and API keys are left out.
- Never included: the password hash, sign-in sessions, agent keys, recovery codes, login failures
  and the audit log.
- `manifest.json` is written last, so its counts are what was actually written:

```json
{
  "app": "finpilot",
  "schema_version": 1,
  "created_at": "2026-12-09T18:30:00+00:00",
  "counts": { "accounts.json": 3, "transactions.json": 1204 },
  "notes": { "money": "..." }
}
```

`schema_version` changes when a file or a field is removed or changes meaning. Adding a field does
not change it.

The archive is not encrypted. Keep it somewhere private.
