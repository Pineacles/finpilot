# Notification ingest: forwarding phone notifications

FinPilot can show a card or bank payment within minutes instead of waiting for the statement. A
small forwarder app on the phone posts each payment notification to FinPilot; the notification
becomes a **pending** transaction, and the statement import later upgrades the same row to
**booked** (nothing is duplicated).

## Endpoint

`POST /api/ingest/notifications`

- Header `X-API-Key: <ingest key>`. Create it with `python -m app.cli create-agent-key --email <you> --name phone --scope ingest --ingest-source viseca_push`
  (or the agent keys API); the key is shown once. An ingest key can
  call this endpoint only: read and write keys and browser sessions are refused (`403` / `401`).
- `Content-Type: application/json`, body at most 8 KB. Anything else is refused (`415`, `413`).
- Rate limit: 60 requests per minute per key (`429`).

### Payload

| field | type | required | notes |
|---|---|---|---|
| `text` | string, max 2000 | yes | the notification body |
| `posted_at` | ISO 8601 date-time with timezone | yes | when the phone received it; older than 7 days or more than 10 minutes in the future gives `422` |
| `title` | string, max 200 | no | the notification title; it is read together with `text` |
| `app` | string, max 128 | no | package or app name (`package` is accepted as an alias); informational |
| `event_id` | string, max 128 | no | the forwarder's own notification id (`id` is accepted as an alias) |
| `source` | string | no | must equal the source the key is bound to, else `403` |

Without `event_id`, FinPilot uses a hash of `app`, `title`, `text` and `posted_at`, so a retry of
the same notification is still recognised. Always send an `event_id` when the forwarder has one.

```
curl -X POST https://finpilot.example.com/api/ingest/notifications \
  -H "X-API-Key: fp_i_REPLACE_WITH_YOUR_KEY" \
  -H "Content-Type: application/json" \
  -d '{"event_id": "1731330180000-17", "app": "com.example.cards", "title": "Card payment",
       "text": "CHF 23.50 at Example Kiosk", "posted_at": "2026-11-11T14:03:00+01:00"}'
```

### Answers

| status | body | meaning |
|---|---|---|
| `201` | `{"status": "pending_created" \| "linked_booked" \| "duplicate", ...}` | stored; a pending row was created, or the payment was already in the ledger |
| `202` | `{"status": "unparsed" \| "unrouted", ...}` | stored for review: the text was not understood, or no single account fits |
| `200` | `{"status": "ignored", ...}` or `"retry": true` | a declined payment (nothing booked), or the same notification again (no-op) |
| `401` / `403` | | no valid key, or the key is not an ingest key for this source |
| `413` / `415` / `422` / `429` | | too large, not JSON, invalid fields, rate limited |

Answers never contain amounts or text. Raw notification text is stored encrypted (so a pattern fix
can be applied later) and is deleted after the retention period; it is never written to logs.

## Through the MCP server

A forwarder program that runs next to FinPilot's MCP server (stdio) can hand over a notification
with the tool `ingest_notification` instead of calling the HTTP endpoint itself, so the two
programs share no address or key handling.

The forwarder runs its **own server instance**, started with `FINPILOT_MODE=ingest`: that instance
lists and runs only `ingest_notification` and needs only `FINPILOT_URL` and `FINPILOT_INGEST_KEY_FILE`
(give it no read or write key). Every other instance (the one an assistant uses) neither lists nor
runs the tool, whatever keys it has. The arguments mirror the payload: `event_id`, `app`,
`text`, `posted_at`, optional `title` and `source`. The tool posts to the same endpoint with an
ingest key read from the file named by `FINPILOT_INGEST_KEY_FILE` (mode 600); it never uses the
read or write key, is not behind the write gate, and refuses with `no_ingest_key` when no ingest
key is configured.

The first line of the answer is for a program. On success it is one of `pending_created`,
`linked_booked`, `duplicate`, `unparsed`, `unrouted`, `ignored` or `retry` (the same notification
again). A failure is an error whose first word is `key_refused` (401/403), `invalid_notification`
(413/415/422, or a field that would be refused), `rate_limited` ("Rate limited ... Wait N
seconds"), `unreachable` (no answer, timeout, 5xx) or `no_ingest_key`. The text and amounts are
never echoed in an answer or a log. The tool is for the forwarder only: it is absent from an assistant's instance, and its
description also tells a language model not to call it.

## What happens to a notification

1. The same notification twice is a no-op (`notifications` is unique per user, source and id).
2. It is parsed by the connector of the key's source (a table of wordings; see below).
3. It is routed to an account: by the card's last four digits, then by an account label, then the
   only account of that kind. If that is not unambiguous, it waits in the review queue as
   `unrouted` (assign an account or dismiss); nothing is guessed. A payment in another currency
   than the account is not converted and waits as well.
4. If the statement already booked the payment, the notification links to that row. If the same
   purchase already arrived through another channel (push and e-mail) within 30 minutes, it links
   to that row. Otherwise a pending row is created and categorized with the normal rules.
5. A **declined** payment creates nothing. Text that matches no pattern is kept `unparsed`.

Review queue (`GET /api/review`, kind `notification`): `POST /api/review/notifications/{id}/assign`
(`{"account_id": ...}`), `/dismiss`, `/reparse`, and `POST /api/review/notifications/reparse` for
all unparsed notifications after a pattern was added.

## Wordings the card parser reads

The patterns live in `backend/app/connectors/viseca_notification.py` as a table (`PATTERNS`). Each
entry has a name, a kind (`purchase` or `refund`), a regex built from an amount and a merchant
fragment, and example texts. Currently, in German and English:

- `Sie haben CHF 23.50 bei <merchant> bezahlt`
- `Kartenzahlung | Zahlung | Transaktion | Einkauf: CHF 23.50 bei <merchant>` (optionally
  `von`/`über`, a trailing `am 12.11.2026 um 14:03`, a card clause such as `mit Karte 1234`)
- `Neue Transaktion: <merchant>, CHF 8.90`
- `Rückerstattung | Gutschrift von CHF 12.00 von <merchant>` (money in)
- `You paid CHF 23.50 at <merchant>`, `Card payment | Payment | Purchase: CHF 23.50 at <merchant>`,
  `New transaction: <merchant>, CHF 8.90`, `Refund of CHF 12.00 from <merchant>`

The title and text are read together, amounts may be `CHF 1'234.50`, `1.234,50 EUR` or `12,40 CHF`,
and a card is recognised from `Karte 1234`, `card ending in 1234`, `Visa *1234` or `•••• 1234`.
Texts with `abgelehnt`, `declined`, `rejected` or similar and an amount are treated as declined.
These wordings are plausible guesses until real samples are available. To support a new wording:
add a `NotificationPattern` to the table with an example, run the tests (they check every example),
deploy, and press "reparse" in the review queue.

The bank notification text (`valiant_mail`, German: `Belastung von CHF 30.02 auf dem Konto main.
Neuer Saldo CHF 6'170.84.`, also `Gutschrift`) is read by the mail reader, not by this endpoint. A
balance in such a notification is stored as an observation next to the ledger's own figure and
never changes the ledger.

## Setting up an Android notification forwarder

Any app that can forward notifications as an HTTP POST with a custom JSON body works; FinPilot
endorses none. Examples only: automation apps such as Tasker or MacroDroid (an HTTP request
action with a notification trigger), and open-source notification-forwarding apps from F-Droid
that can post a templated JSON body to a URL. Generic steps:

1. Create an `ingest` key in FinPilot, bound to the source of the card app's notifications.
2. In the forwarder, filter to the card app's package only (so no other notifications leave the
   phone) and grant it notification access.
3. Configure an HTTPS POST to `https://<your FinPilot host>/api/ingest/notifications` with the
   header `X-API-Key: <key>` and `Content-Type: application/json`.
4. Map the notification fields to the JSON body: package to `app`, title to `title`, text to
   `text`, post time to `posted_at` (ISO 8601 with offset), and the notification key or id to
   `event_id` when the app offers one.
5. Send a test notification and check the pending transaction, or the review queue if it was not
   understood. Keep the key secret and revoke it in FinPilot if the phone is lost.
