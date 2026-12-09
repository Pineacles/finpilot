# Weekly recap

The Overview has a **Last week** card (a widget like the others: hide, move or resize it with Edit layout).
It covers the most recent full week, Monday to Sunday, and shows:

- what was spent, against the week before, and against the weekly share of your budgets when you have any
  (the overall budget if there is one, else the sum of the category budgets, times 12 and divided by 52);
- the categories that took most, each with its change from the week before;
- unusual payments, using the monthly review's rule (large for its category, or a large first payment to a
  merchant);
- what is due in the next seven days: subscriptions, tracked recurring bills and saved QR-bills (the same
  items the [cash-flow projection](cashflow-forecast.md) uses).

Spending is the same figure as everywhere else: transfers, card bill settlements and confirmed trips are not
spending.

## API

`GET /api/dashboard/weekly-recap`, session only, per user, 30 requests a minute. Nothing is stored.

## E-mail

There is no e-mail version. FinPilot reads mail over IMAP (see `mail-reader.md`) but has no way to send it,
and adding a sending provider was left out on purpose. If a send path is added later, the recap payload
above is what it would render.
