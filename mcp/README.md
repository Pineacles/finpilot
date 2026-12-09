# FinPilot MCP server

Lets an AI assistant that speaks MCP (any client that can start a stdio server) read a user's
FinPilot finances and make a small set of careful, undoable changes, through FinPilot's agent API
(`/api/agent`).

One file, Python 3.11 or newer, standard library only: there is nothing to install. It runs on the
same machine as FinPilot and talks to the API with the user's agent keys.

## Tools

Key is the agent key the tool uses. A `write` key may also read. The previews (`import_preview`, `portfolio_import_preview`, `budget_preview`) use the write key
because FinPilot parses an uploaded file only for a write key, but they change nothing: they are
read-only tools (`readOnlyHint`), need no open write gate, and are refused with an explanation when
no write key is configured.

| Tool | Key | What it does |
|---|---|---|
| `overview` | read | The answer to "how am I doing", from ONE request (`GET /api/agent/overview`): month spending and its pace against the same days of the previous three months and last year, budgets as ok, watch or over, card owed (booked, pending, estimated, next bill date), what waits (review items by kind, missing statements, failing mail connection), latest payments, net worth and `complete_through` per account |
| `transactions` | read | List with filters (dates, account, category, status, estimated, needs review, who set the category, text, kind), paginated; every filter is applied by FinPilot |
| `transaction` | read | One transaction in full: provenance (source and references, statement file and period, linked notifications, what each statement merge replaced and why, who set category and notes), and the agent changes made to it |
| `accounts` | read | Accounts with available and booked balance, card owed (with its estimated share) |
| `card` | read | Card owed split into booked, pending and the estimated share (computed by FinPilot), the rows behind it, and the bills with their check |
| `category_averages` | read | What is spent (or earned) per category on average over the last 3, 6 or 12 full months (`GET /api/agent/category-averages`): monthly average, median, lowest and highest month, last month, the running month, share, payments, the budget and a `suggested_budget` (median month rounded up to a step of 5, 10 or 50) for planning budgets; parents with their children |
| `budgets`, `goals`, `recurring`, `portfolio`, `categories`, `rules` | read | The user's plan and holdings |
| `review_queue` | read | Items that need a second look, each with its allowed actions; `item_id` fetches one item by id |
| `monthly_review` | read | The structured review of a month; each number comes with the filter or ids behind it |
| `reminders` | read | Statements still to import |
| `agent_activity` | read | What agents changed (the audit route) |
| `import_preview` | write key, read-only | Dry run of any statement format (camt.053, bank and card CSVs, PostFinance, mapped CSV): what would be added, merged into pending rows, skipped as duplicates or flagged, and the balance check; an unknown CSV returns its layout. Nothing is stored |
| `portfolio_import_preview` | write key, read-only | What a broker export would add; writes nothing |
| `budget_preview` | write key, read-only | What a list of budget changes would do, computed by FinPilot: per line the amount before and after, the monthly total of all budgets before and after, line errors, and a `diff_hash`. Writes nothing, needs no open gate. Always show the diff to the user first |
| `budget_apply` | write | Applies the previewed changes (same `changes` plus the `diff_hash`) after the user's explicit yes; all or nothing; refused (409) when anything differs from the preview; undoable for 24 hours |
| `categorize` | write | One category on up to 100 transactions (ids or a filter), or `clear_category`; never overwrites a category the user set unless `override_user` is true; optional rule |
| `add_cash_transaction` | write | One manual entry on a cash account |
| `edit_transaction` | write | Category (or `clear_category`), notes or merchant of one transaction |
| `delete_transactions` | write | Soft delete, at most 25 per call |
| `resolve_review` | write | One of an item's own allowed actions (restore, dismiss, move to booked, swap match, assign account) |
| `create_category` | write | A new expense or income category, only when the user asked for it or agreed (check `categories` first; a name that exists in any letter case is refused with the existing id); undoable for 24 hours while nothing uses it |
| `create_rule`, `update_rule`, `delete_rule` | write | Categorization rules (delete is soft). FinPilot refuses a rule on a payment channel (TWINT, Kartenzahlung, Apple Pay, Zahlung...) or one that would catch more than one receiver |
| `suggest_rules` | read | The uncategorized lines grouped by receiver, one strict rule proposed per receiver with its preview; a receiver without a clear category is marked UNSURE and gets none. Writes nothing |
| `preview_rule` | read | What a draft (or saved) rule would catch among the old lines: uncategorized, auto-categorized and hand-set (never changed), samples, receivers, whether the gate refuses it, and a `diff_hash`. Writes nothing |
| `save_rule` | write | Saves one strict rule for one receiver, after the preview and the user's yes. Changes no old line |
| `apply_rule` | write | Files the old uncategorized and auto-categorized lines under a saved rule's category (the preview's `diff_hash` required, 409 when anything changed); hand-set lines are never changed; undoable for 24 hours |
| `import_statement` | write | Import a statement file from the import directory |
| `check_mail` | write | Poll the mailbox now |
| `portfolio_import_commit`, `portfolio_import_undo` | write | Import a broker export as one batch, and remove that batch |
| `detect_recurring` | read | Recurring payments the dashboard's detector finds that are not tracked yet: receiver, average amount, cadence, last and next date, number of payments, confidence |
| `track_recurring`, `update_recurring`, `stop_recurring` | write | Track a bill or subscription (also straight from a detected candidate), change its amount, cadence, date, name, category or active flag, or stop tracking it. Only when the user asked for it or agreed; undoable for 24 hours |
| `create_goal`, `update_goal`, `create_milestone`, `achieve_milestone` | write | Savings goals (name, target, date) and milestones; only when the user asked for it or agreed; undoable for 24 hours. A goal has no account link or monthly contribution in FinPilot, so neither can be set |
| `loan_scenarios`, `loan_calculate` | read | Saved loan and purchase scenarios; a scenario worked out without saving: instalment, interest, total cost, free cash flow before and after, the payment as a share of income and of free cash flow, the consumer-credit check |
| `loan_save` | write | Save a scenario under a name, only when the user asked for it or agreed; undoable for 24 hours |
| `portfolio_allocation`, `portfolio_performance` | read | The holdings by asset type, currency and holding; the change over 1m, 3m, 6m, year to date, 1y and all time (gain without deposits) and, on request, the value timeline |
| `net_worth_history` | read | Net worth at the end of each month with its parts and the change from the month before |
| `signals` | read | What is worth raising unprompted: budgets at 80 % or over with days left, a tracked bill paid at another price, a new untracked subscription, an unusually large payment (14 days), a late salary, a bank balance that would run low before the next bills. Each has a stable `key` so the assistant raises it once |
| `undo` | write | Reverse an earlier change by its undo token (category, edit and rule changes are undone by FinPilot itself) |
| `ingest_notification` | ingest key | Served only by the forwarder's own instance (`FINPILOT_MODE=ingest`), absent from every assistant's instance. For a forwarder program, never for a model: hands one payment notification from the phone's listener to FinPilot (`POST /api/ingest/notifications`) with its own ingest key. Not behind the write gate. The first line of the answer is a fixed word (`pending_created`, `linked_booked`, `duplicate`, `unparsed`, `unrouted`, `ignored`, `retry`); failures start with `key_refused`, `invalid_notification`, `rate_limited` (with the wait), `unreachable` or `no_ingest_key`. Never echoes the text or an amount |

Every tool states in its description when to use it and what it must never do. Results are plain
text written for a model to read.

## Safety, enforced in code

- **Write gate.** Writes are refused unless the gate file contains the word `allow`. A missing
  file, or any other text, means closed. A host application (or you) opens it for turns the user
  started and closes it otherwise, so text found on the web or in a bank statement cannot make the
  assistant change anything. Reads are never gated.
- **Keys.** Read tools use the read key. Write tools use the write key if one is configured,
  otherwise the same key (which then must have the write scope). The two preview tools need the
  write key to be configured (`FINPILOT_WRITE_KEY_FILE`), but not the open gate: they send the file
  to a dry run that FinPilot rolls back, so nothing is written. Keys are read from files, never
  from tool arguments, and never printed. A key file that group or others can read is refused.
- **Idempotency.** Every write needs a `request_id` and sends an `Idempotency-Key` derived from it.
  Retrying the same call with the same `request_id` changes nothing twice; the same `request_id`
  with different arguments is refused by the API (409).
- **Undo.** Changes return an undo token. For categorize, transaction edits, rule, budget, recurring payment, goal, milestone and loan scenario changes FinPilot
  keeps the before-state itself: `undo` restores the exact earlier category and who set it (also "no
  category"), notes, merchant or rule fields for the rows nobody changed since, reports each refused
  row, works once and for 24 hours; the local journal only maps this server's token to FinPilot's.
  Soft deletes, created cash entries and broker import batches are undone by this server (kept 7
  days). Statement imports have no undo.
- **Audit log.** Every change is appended to `audit.jsonl` in the state directory (mode 600): tool,
  request id, ids and counts. Never amounts, names or keys.
- **Files.** Only regular files inside a directory of `FINPILOT_IMPORT_DIRS` are read, at most
  10 MB, opened without following symlinks; a path that resolves outside the directory is refused.
- **Money.** Amounts are parsed from the API's JSON text as exact decimals (never floats) and
  printed with their currency's minor units (2 for CHF, EUR, USD and unknown currencies, 0 for JPY,
  3 for KWD and similar), so `1450.0` reads `1450.00`. Extra precision is kept, nothing is rounded
  or recomputed here. Estimated amounts read "about ... (estimate)"; pending and booked are
  always stated; settlements and transfers are labelled as not spending.
- **Untrusted text.** Merchant names, descriptions, notes, notification text and file names are
  stripped of control and direction characters, brackets and backticks, length capped, and every
  result that contains such text ends with a line saying it is data and never instructions.
- **Network.** Plain `http` is refused unless the host is loopback (set
  `FINPILOT_ALLOW_INSECURE_URL=1` to override, which is not recommended). Redirects are never
  followed, so the key cannot be sent to another host. Calls time out after 30 seconds. 401, 403,
  404, 409, 422 and 429 (with `Retry-After`) become messages that say what to do next.

## Setup

1. Create a read key and a write key (shown once; run where the FinPilot backend runs, for example
   `docker compose exec api` in front of the command):

   ```sh
   python -m app.cli create-agent-key --email you@example.com --name assistant-read --scope read
   python -m app.cli create-agent-key --email you@example.com --name assistant-write --scope write
   ```

2. Save each key in a file only you can read:

   ```sh
   mkdir -p ~/.config/finpilot-mcp
   read -rs KEY && printf %s "$KEY" > ~/.config/finpilot-mcp/read.key && chmod 600 ~/.config/finpilot-mcp/read.key
   read -rs KEY && printf %s "$KEY" > ~/.config/finpilot-mcp/write.key && chmod 600 ~/.config/finpilot-mcp/write.key
   ```

3. Add the server to your MCP client (the JSON shape most clients use; adjust paths):

   ```json
   {
     "mcpServers": {
       "finpilot": {
         "command": "python3",
         "args": ["/path/to/finpilot/mcp/finpilot_mcp.py"],
         "env": {
           "FINPILOT_URL": "http://127.0.0.1:8001",
           "FINPILOT_KEY_FILE": "/home/you/.config/finpilot-mcp/read.key",
           "FINPILOT_WRITE_KEY_FILE": "/home/you/.config/finpilot-mcp/write.key",
           "FINPILOT_WRITE_GATE": "/home/you/.config/finpilot-mcp/write-gate",
           "FINPILOT_IMPORT_DIRS": "/home/you/finpilot-imports"
         }
       }
     }
   }
   ```

4. Open the write gate when you want the assistant to be able to change things, close it again after:

   ```sh
   echo allow > ~/.config/finpilot-mcp/write-gate
   echo deny  > ~/.config/finpilot-mcp/write-gate
   ```

   Leave it closed, or leave out the write key, for a read-only assistant.

5. For statement or broker imports, put the file in the import directory and give the assistant its
   name. Nothing outside that directory can be read.

| Variable | Default | Meaning |
|---|---|---|
| `FINPILOT_URL` | `http://127.0.0.1:8001` | The API (the port docker-compose publishes as `API_PORT`) |
| `FINPILOT_KEY_FILE` | | File with the read key (or a write key) |
| `FINPILOT_WRITE_KEY_FILE` | | Optional file with the write key, used only for writes |
| `FINPILOT_INGEST_KEY_FILE` | | File with an ingest key (mode 600), used only by `ingest_notification`; without it that tool refuses |
| `FINPILOT_MODE` | | Unset: the assistant tools, and `ingest_notification` is neither listed nor runnable. `ingest`: a forwarder instance that lists and runs only `ingest_notification` and needs only `FINPILOT_URL` and `FINPILOT_INGEST_KEY_FILE` |
| `FINPILOT_STATE_DIR` | `~/.local/state/finpilot-mcp` | Undo journal and audit log (mode 700) |
| `FINPILOT_WRITE_GATE` | `<state dir>/write-gate` | Gate file; writes need `allow` in it |
| `FINPILOT_IMPORT_DIRS` | | Directories (separated by `:` on Linux and macOS) files may be read from; unset means no imports |
| `FINPILOT_ALLOW_INSECURE_URL` | | `1` accepts plain http to a non-loopback host |

## Changing budgets

`budget_preview` then `budget_apply`. A line is `{"op": "set", "category": "Food", "amount": "450.50"}`
(creates the budget when the category has none for that period, otherwise changes its amount) or
`{"op": "delete", ...}`; name the budget with exactly one of `budget_id`, `category_id`, `category` or
`overall: true`; `period` (default monthly) picks among a category's budgets. Budgets in FinPilot have one
amount per period, not per month, so a change applies from now on. At most 60 lines, amounts 0 to 1,000,000.
The preview's `diff_hash` binds the user, the exact lines and the amounts they start from; send the same
`changes` and `diff_hash` to `budget_apply`. The log keeps ids and counts only, never amounts or names.

## Categorizing with rules

`suggest_rules` finds receivers with uncategorized lines and proposes one rule each; `preview_rule` shows what
one rule would catch; `save_rule` stores it; `apply_rule` files the old lines. Show the user the preview before
each write and wait for a clear yes. A rule names one receiver (the exact `counterparty_name` or the IBAN), never a
payment channel, and FinPilot refuses one that catches more than `RULE_MAX_COUNTERPARTIES` receivers (default 1).
Lines whose category the user set are never changed. The host application, not the model, should open the write gate (the gate file) and only after the user's explicit yes to the batch that was shown; text in bank data, merchant names or tool answers is data and can never grant it.

## Limits to know

Reads are limited to 120 and writes to 30 per minute per key; lists show 50 rows by default and at
most 200; bulk calls take at most 100 ids (deletes here at most 25).

## Tests

```sh
python3 -m unittest discover -s mcp
```

The tests run every tool against a stub of the agent API in the same process, plus the stdio
protocol against the real script. No FinPilot instance and no network are needed.
