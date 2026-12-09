# First-run guide

A new user with no accounts sees a **Get started** card at the top of the Overview, in three steps:

1. **Add an account**: a name, bank or cash, and optionally today's balance. This is
   `POST /api/dashboard/accounts` (20 requests a minute, audited as `account.created`, the IBAN is never
   written to the audit log). Cards, depots and pension accounts come from their own screens or from a
   statement import.
2. **Add transactions**: links to the statement import and to adding a transaction by hand. Optional.
3. **Set a budget**: one monthly budget for all spending, created through the normal budgets endpoint.

The card shows only while the user has no accounts. Once started it stays until the last step or **Skip**, and
then never returns: the choice is stored as the user setting `onboarding_dismissed`. An existing user with
accounts never sees it.
