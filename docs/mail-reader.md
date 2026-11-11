# Mail reader

The reader reads the notification mails of your bank and card issuer from your own mailbox and
feeds them into the same live ingest as a pushed phone notification (`docs/notification-ingest.md`),
so payments appear as pending rows within minutes. It speaks plain IMAP over TLS, so any provider
works; nothing is specific to one mail service.

## Settings

Set them on the settings page (group "Mail") or with `PUT /api/settings`. All are per user; the
password is encrypted at rest and only ever shown as `********`.

| key | meaning | default |
|---|---|---|
| `mail_imap_host` | IMAP server, for example `imap.example.com` | none |
| `mail_imap_port` | TLS port | `993` |
| `mail_username` | login name | none |
| `mail_password` | password or app password (secret) | none |
| `mail_folder` | folder to read | `INBOX` |
| `mail_poll_minutes` | polling interval, `0` = off | `5` |
| `mail_sender_overrides` | JSON, connector code to sender address or bare domain | none |
| `mail_trusted_authserv` | authserv-id(s) your provider writes into `Authentication-Results`, comma separated | derived for Gmail, otherwise required |

`mail_sender_overrides` example: `{"valiant_mail": "noreply@bank.example", "viseca_notification":
"cards.example"}`. A value is a full address (exact match) or a bare domain (any address of exactly
that domain); several are comma separated. A connector reads mail only when it has a sender; the
bundled connectors ship with none, so nothing is read until you name your senders. One sender
belongs to one connector. Only plain ASCII addresses are accepted (they go into an IMAP search).

The authserv-id is the first word of the `Authentication-Results` header your provider adds to
every received mail (open "show original" on any mail and look for it). For Gmail it is
`mx.google.com` and is derived from `imap.gmail.com`. Without one the reader trusts nothing.

Example for Gmail: turn on 2-step verification, create an app password under the account's
security settings, then use host `imap.gmail.com`, your address as user name and the 16 character
app password. Use "Test connection" (`POST /api/sync/gmail/test`) to check the login: it answers
success or a fixed failure text and never repeats what the server said.

## What the reader trusts

The `From:` header proves nothing. A message is parsed only when
1. it has exactly one `From:` header with exactly one address, equal to a configured sender, and
2. the topmost `Authentication-Results` header written by a trusted authserv-id reports `dkim=pass`
   for a signing domain aligned with the `From:` domain (same domain, or one a subdomain of the
   other; a bare top-level domain never counts).

A message that fails is counted as rejected with a fixed reason (`sender`, `dkim`, `too_large`,
`unreadable`), never parsed and never stored. It is not retried (nothing a retry could change) and
it does not hold the cursor back. The count shows in the job note ("2 rejected") and in the audit
row `mail.poll`; only the UID and the reason are logged.

Mail that passes but is not understood is stored as an `unparsed` notification (raw text
encrypted, purged by `raw_purge`) and shows in the review queue. Nothing is guessed. The card
issuer's wording is a table of patterns (`app/connectors/viseca_notification.py`); add examples
there once you have real samples.

## How it runs

- Job `mail_poll`, per user, ticks every minute and polls when the user's interval is due.
  Manual: "Poll now" (`POST /api/sync/gmail`) or `python -m app.cli run-job mail_poll --email ...`
  (both ignore interval and backoff).
- IMAP runs in a worker thread (30 s socket timeout, 2 minute deadline), one poll per user at a
  time, one user's failure never affects another.
- Read only: the folder is opened with EXAMINE and mails are fetched with `BODY.PEEK[]`; nothing is
  marked read, moved or deleted. Mails over 2 MiB are skipped without being downloaded.
- Cursor per user and folder (`mail_cursors`: UIDVALIDITY plus last UID). A new folder or a changed
  UIDVALIDITY rescans the last 14 days; duplicates are impossible because notifications are
  idempotent by Message-ID.
- Failures back off exponentially (the interval doubled per consecutive failure, capped at 6 h).
  `GET /api/sync/status` (source `gmail`) shows the last success, the error class (`dns`,
  `refused`, `tls`, `timeout`, `auth`, `folder`, `protocol`, `config`, `storage`, `unknown`), the
  streak start and the next attempt. After 3 failures in a row the review queue shows a
  `mail_connection` item ("failing since ...").
- Privacy: message text is never logged; stored raw text is encrypted; audit rows hold counts.
