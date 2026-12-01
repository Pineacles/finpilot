# Names check and trips (plan, 2026-12-01)

Owner: "I need a nice way to fix everything, and Korea or Japan has a lot of things I don't remember and are not
important for my normal life." The first import has 2,568 Valiant lines (2024-01 to 2026-11), 387 of them in foreign
currency (KRW 210, USD 96, JPY 44, EUR 31, HKD 3).

## 1. Trips
- Detect trip candidates from the ledger: runs of card payments in one foreign currency (original_currency not the
  account currency), at least 5 payments, gaps of at most 3 days. A candidate shows the currency, the country name
  (KRW Korea, JPY Japan, ...), first and last day, the number of payments and the CHF total. USD and EUR spread over
  the year (online shops) must not form a trip: require the payments to cluster in time.
- The owner confirms a candidate with a name (default "Korea, May 2025"), can stretch the dates by a few days to catch
  flights and CHF-billed hotel bookings around it, and can add or remove single transactions.
- Model: a `trips` table (id, user_id, name, start, end, created_at) and a nullable `transactions.trip_id`
  (FK, ON DELETE SET NULL), with an Alembic migration and per-user scoping like every other table.
- A confirmed trip sets all its transactions to category Travel with category_source "trip". It keeps them out of the
  names check and, by default, out of the everyday averages: budgets, the "usual month" figures and category trends
  (one switch in the trip to count it anyway). The trip itself gets a summary card: total, per day, top categories
  inside the trip, which stay visible on the trip page only.
- Removing a trip restores the previous category of each transaction (keep it in merge_log or a column) unless the
  owner changed it by hand in between.

## 2. Names check page (/names)
- One row per shop: transactions grouped by the normalised raw merchant (reuse `categorization` normalisation), trip
  transactions excluded.
- Each row:
  - 2 or 3 raw bank texts as examples (expandable to all);
  - the current merchant name and category;
  - how it was decided (exact pattern, loose guess, AI, rule, you);
  - count, total, first and last date.
- Default order: unchecked rows first, then loose guesses before exact matches, then by money times count, so the top
  of the list covers most spending.
- Filters: unchecked, loose guesses, uncategorised, one category, search over raw text and counterparty.
- Actions on a row, applying to all its transactions:
  - rename (picks an existing merchant or creates one, and adds the row's pattern to it so future imports match);
  - change category;
  - merge with another row;
  - split out selected transactions;
  - mark as checked.
  A change made by hand earlier on a single transaction is never overwritten silently: the row shows "3 set by you"
  and asks.
- Progress at the top: "180 of 340 names checked, covering 92 % of the money", where checked rows leave the default
  view.
- Keyboard: J/K move, E rename, C category, Enter check, M merge.
- Phone layout works (one column, actions in a sheet).
- Design: docs/design/DESIGN.md, "Refined glass", palette "Graphite and iris".

## 3. Suggestions (phase 2, after 1 and 2 work)
A pass proposes a merchant name and category per unchecked row with a confidence; rows above a threshold can be
accepted in bulk ("accept 140 confident suggestions"). Private data must stay on the server: use the local model
through the server's llm-broker, never an external API. Phase 2 needs the owner's go after phase 1 is in use.

## Rules
- Tests first.
- User scoping on every new endpoint, with tests that another user's rows are invisible.
- Gates green; commit-check; no AI attribution, no em dashes; push; redeploy api and web.
