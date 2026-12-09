# Swiss QR-bill

`/bills` reads a Swiss QR-bill from a photo, a screenshot, a PDF or pasted text, checks it and keeps it as
a bill to pay (creditor, IBAN, amount, reference, message, due date). **Everything is local**: pasted text is
parsed in the API process, a file is decoded by a sandboxed child process (address-space and CPU limits, a
timeout, pixels only), and no outside service is contacted.

## What is validated

Per the Swiss Payment Standards, "Implementation Guidelines QR-bill" (payload version 2.x):

- header `SPC`, version `02xx`, coding `1`, `EPD` trailer, at most 997 characters;
- IBAN of the creditor: CH or LI, 21 characters, ISO 7064 mod 97-10 check digits;
- QR-IBAN (institution id 30000 to 31999) requires a QR reference (`QRR`); a normal IBAN takes a
  creditor reference (`SCOR`) or none (`NON`);
- QR reference: 27 digits, recursive mod 10 check digit; creditor reference: ISO 11649, `RF`, check digits
  mod 97; `NON` carries no reference;
- amount: optional (an open amount), `0.01` to `999999999.99` with two decimals; currency `CHF` or `EUR`;
- creditor address: structured (`S`) or combined (`K`, accepted with a warning), name, town, two-letter
  country; the reserved ultimate creditor must be empty; the debtor is optional and checked the same way;
- message and billing information together at most 140 characters.

Problems are returned as issues (`error` or `warning`). A bill with an error cannot be saved.

## Saved bills

Saving stores the fields above in `qr_bills` (migration 0009), per user. The same payload is saved once per
user (a SHA-256 of the normalised payload). Mark a bill paid, reopen or delete it. An open bill with an
amount and a due date enters the [cash-flow projection](cashflow-forecast.md) on that date (an overdue one
the next day). Bills are part of the data export.

A saved bill is a reminder with the payment details. FinPilot does not pay it and does not create a
transaction: the payment shows up when you import the statement.

## API

Session only, per user, rate limited, audited (`qr_bill.created`, `updated`, `deleted`, `scanned`; the audit
rows never hold the payload, IBAN or file).

| Route | Limit | |
|---|---|---|
| `POST /api/dashboard/qr-bills/parse` `{payload}` | 30/min | check text, never saves |
| `POST /api/dashboard/qr-bills/scan` (multipart `file`, 8 MB) | 10/min | decode an image or PDF, never saves |
| `GET /api/dashboard/qr-bills` | | the user's bills |
| `POST /api/dashboard/qr-bills` `{payload, due_date?}` | 30/min | save; 422 with issues, 409 if already saved |
| `PATCH /api/dashboard/qr-bills/{id}` `{status?, due_date?, clear_due_date?}` | 30/min | |
| `DELETE /api/dashboard/qr-bills/{id}` | 30/min | |

Dependencies added: `zxing-cpp` (QR decoding, Apache-2.0, bundled C++), and `pypdfium2` and `pillow`, which
were already installed through `pdfplumber` and are now pinned because the QR worker imports them directly.
