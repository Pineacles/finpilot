# Cash-flow projection

`/cashflow` shows where each bank and cash account is heading over the next 30, 60 and 90 days, per
account and in total, as a chart with the expected payments and the assumptions listed beside it. It is
a projection from your recurring items and budgets, not a prediction of one-off events.

## How it is built

1. **Start**: today's balance of every bank and cash account.
2. **Recurring income**: income that arrived at a regular interval (the same detection as
   [subscriptions](subscriptions.md), run on money in).
3. **Recurring spending**: subscriptions you have not ignored or cancelled, plus tracked recurring
   expenses (a tracked one wins over a detected one with the same name). A late item is assumed to arrive
   tomorrow; one that looks stopped is left out.
4. **Everyday spending**, one of:
   - an overall budget: the budget minus the recurring items;
   - category budgets: each budget minus the recurring items in that category, plus the trailing 90-day
     average of categories without a budget;
   - no budget: the trailing 90-day average of spending that is not recurring.

   It is spread evenly over the days and taken from the account with the most activity.
5. **Currency**: only amounts in the base currency enter the total. An account in another currency is
   projected from its own recurring items and left out of the total.

Not predicted: portfolio value, credit card bills as such (card purchases count as everyday spending the
day they are made), one-off bills and unexpected income.

## API

`GET /api/dashboard/cashflow/forecast?days=30..90` (default 90), session only, per user, 30 requests a
minute. Returns `dates`, `total` and per `accounts` entry `start`, `milestones` (30/60/90), `lowest` and a
daily `series`, the `events` behind the steps, and the `assumptions` as text.
