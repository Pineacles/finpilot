# Subscriptions

`/subscriptions` lists recurring charges found in your transactions: what each costs a month and a year,
when the next charge is expected, and price changes. Detection runs on every request over the last 900
days of spending (transfers, card bill settlements and confirmed trips are left out); nothing about the
charges themselves is stored.

A merchant is a subscription when it charged a similar amount at a regular interval:

| Period | Gap in days | Charges needed |
|---|---|---|
| weekly | 7 (plus or minus 2) | 4 |
| monthly | 30 (plus or minus 5) | 3 |
| quarterly | 91 (plus or minus 8) | 3 |
| yearly | 365 (plus or minus 15) | 2 |

Only the newest unbroken run counts, so a switch from yearly to monthly billing is read as monthly.
Amounts within 35 percent of the latest charge belong to the run; a change of more than 1 percent (and
0.50) is reported as a price change for 12 months. A charge more than five days late is marked late; two
periods without a charge marks it as stopped and drops it from the totals. Rent and similar fixed costs
are recurring charges too: ignore what you do not want counted.

## Decisions

Confirm, ignore or mark cancelled (optionally with the date you cancelled). The decision is stored per
normalised merchant name in `subscription_states` (one row per user and name, removed with the user).
A cancelled subscription that is charged again after the cancellation date is flagged "Still charged".

## API

Session only (agent keys cannot reach it), per user, rate limited, audited.

- `GET /api/dashboard/subscriptions` (60/minute): subscriptions and totals per currency.
- `POST /api/dashboard/subscriptions/decision` (30/minute): `{key, status, cancelled_on?}` with status
  `confirmed`, `ignored`, `cancelled` or `suggested` (takes the decision back). Writes an audit row
  `subscription.decision`. 404 when the key is not a subscription of the signed-in user.
