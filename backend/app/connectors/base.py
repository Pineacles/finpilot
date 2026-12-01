"""Connector contract (revival plan C.2): data classes and Protocols.

Connectors are pure: no database, no network, no clock. Anything that depends
on the current date comes in through `ParseOptions.today`. They raise
`ParseError` for bad input and never log amounts, merchants or IBANs.
"""

from __future__ import annotations

import datetime as dt
from decimal import Decimal
from typing import ClassVar, Protocol

from pydantic import BaseModel, Field, model_validator

from app.models.enums import AccountKind
from app.models.enums import TransactionKind as TxnKind

__all__ = [
    "BANK_POLICY",
    "CARD_POLICY",
    "AccountHint",
    "AccountKind",
    "ColumnMapping",
    "LiveConnector",
    "LiveEvent",
    "MatchPolicy",
    "NotSupported",
    "NotificationIgnored",
    "ParseError",
    "ParseOptions",
    "ParsedStatement",
    "PushPayload",
    "RawMessage",
    "StatementConnector",
    "StatementLine",
    "TxnKind",
]


class ParseError(ValueError):
    """Bad input for a connector. The message is safe to show to the user."""

    def __init__(self, message: str, line_no: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        # 1-based row number for CSV and text, 1-based entry number for XML.
        self.line_no = line_no

    def __str__(self) -> str:
        return f"{self.message} (line {self.line_no})" if self.line_no is not None else self.message


class NotSupported(Exception):
    """A live connector has no parser for this input kind (for example no push format)."""


class NotificationIgnored(Exception):
    """A live parser recognised the text and decided it must not touch the ledger (a declined
    card payment, for example). The reason is a short fixed code, never the text itself."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class MatchPolicy(BaseModel, frozen=True):
    """How a booked line is matched to a pending row (plan B.1).

    The single definition: `app.ingest.matching` imports it. `amount_tolerance_pct` is a percent
    (5 means 5 %), `merchant_min_similarity` is 0..100.
    """

    window_before_days: int = Field(ge=0)  # line date minus pending date
    window_after_days: int = Field(ge=0)  # pending dated after the line
    amount_tolerance_abs: Decimal = Field(default=Decimal("0.00"), ge=0)
    amount_tolerance_pct: Decimal = Field(default=Decimal(0), ge=0)  # percent, 5 means 5 %
    match_on_original_amount: bool = False
    pending_ttl_days: int = Field(default=10, ge=0)
    merchant_required_for_tolerance: bool = False
    merchant_min_similarity: int = Field(default=80, ge=0, le=100)
    # Percent tolerance used ONLY for pending rows whose amount is an estimate (a notification in a
    # foreign currency converted with a stored rate), when the statement line has no original amount.
    estimated_amount_tolerance_pct: Decimal = Field(default=Decimal(5), ge=0)


BANK_POLICY = MatchPolicy(
    window_before_days=6,
    window_after_days=1,
    amount_tolerance_abs=Decimal("0.00"),
    amount_tolerance_pct=Decimal(0),
    match_on_original_amount=False,
    pending_ttl_days=10,
    merchant_required_for_tolerance=False,
)

CARD_POLICY = MatchPolicy(
    window_before_days=3,
    window_after_days=1,
    amount_tolerance_abs=Decimal("2.00"),
    amount_tolerance_pct=Decimal(5),
    match_on_original_amount=True,
    pending_ttl_days=40,
    merchant_required_for_tolerance=True,
)


class AccountHint(BaseModel, frozen=True):
    kind: AccountKind
    institution: str | None
    currency: str | None
    iban: str | None = None
    card_last4: str | None = None
    label: str | None = None
    # A product name the account gets when a statement creates it ("Cumulus Visa"), else a generic one.
    name: str | None = None
    # Card bills: where the bill is paid to (creditor IBAN) and the payment reference of the card
    # account (digits only). They let a bank debit be recognised as this card's bill.
    settlement_iban: str | None = None
    settlement_reference: str | None = None


class StatementLine(BaseModel, frozen=True):
    external_ref: str | None
    date: dt.date  # event date (purchase date for cards)
    booking_date: dt.date | None
    value_date: dt.date | None
    amount: Decimal  # signed, statement currency
    currency: str
    original_amount: Decimal | None = None  # same sign as `amount`
    original_currency: str | None = None
    fx_rate: Decimal | None = None  # CHF per unit of `original_currency`, as the issuer printed it
    description: str
    merchant_raw: str | None = None
    counterparty_name: str | None = None
    counterparty_iban: str | None = None
    # Structured creditor reference (QR reference or ISO creditor reference) of a payment, spaces removed.
    creditor_ref: str | None = None
    card_last4: str | None = None
    bank_tx_code: str | None = None  # e.g. PMNT/CCRD/POSD
    hint_kind: TxnKind | None = None  # settlement for "Ihre Zahlung"
    state: str | None = None  # Viseca BOOKED/BILLED


class ParsedStatement(BaseModel, frozen=True):
    account: AccountHint
    statement_id: str | None
    sequence_no: int | None
    period_start: dt.date | None
    period_end: dt.date | None
    opening_balance: Decimal | None
    closing_balance: Decimal | None
    lines: list[StatementLine]
    warnings: list[str] = []
    # Facts of the statement that no ledger column holds (a card bill's due date, limit and minimum).
    # Never an account number, a merchant or an IBAN: the report that stores it is logged.
    meta: dict[str, str] = {}


class LiveEvent(BaseModel, frozen=True):
    source: str
    external_id: str
    event_at: dt.datetime  # aware
    amount: Decimal | None  # signed
    currency: str | None
    merchant_raw: str | None
    card_last4: str | None
    account_label: str | None
    balance_after: Decimal | None
    # The same payment stated in a second currency (some issuers write "EUR 20.00 (CHF 19.40)"),
    # positive like the text. The ingest uses it when it is in the account's currency.
    second_amount: Decimal | None = None
    second_currency: str | None = None


class RawMessage(BaseModel, frozen=True):
    """A fetched mail, reduced to what a live parser needs."""

    message_id: str
    sender: str
    subject: str
    body_text: str
    received_at: dt.datetime  # aware


class PushPayload(BaseModel, frozen=True):
    """A phone notification forwarded to the ingest endpoint (docs/notification-ingest.md)."""

    source: str
    app: str  # package or app name the forwarder reports; informational
    title: str
    text: str
    posted_at: dt.datetime  # aware
    event_id: str | None = None  # the forwarder's own id; without one a content hash is used


class ColumnMapping(BaseModel, frozen=True):
    """User-defined column mapping for the generic CSV connector."""

    date_col: str
    amount_col: str | None = None
    description_col: str | None = None
    debit_col: str | None = None
    credit_col: str | None = None
    date_format: str = "%d.%m.%Y"
    decimal_separator: str = "."
    invert_amount: bool = False
    currency: str | None = None

    @model_validator(mode="after")
    def _needs_amount_source(self) -> ColumnMapping:
        if not self.amount_col and not (self.debit_col or self.credit_col):
            raise ValueError("Provide amount_col, or debit_col/credit_col")
        return self


class ParseOptions(BaseModel, frozen=True):
    """Everything a parse may depend on besides the bytes."""

    today: dt.date | None = None  # reserved for formats with partial dates
    currency: str | None = None  # statement currency when the file does not say (default: DEFAULT_CURRENCY)
    owner_name: str = ""  # camt.053: account owner, to recognise self-referencing parties
    mapping: ColumnMapping | None = None  # generic CSV only
    max_bytes: int = 20 * 1024 * 1024
    max_rows: int = 100_000  # CSV rows, XML entries, PDF text lines
    max_pdf_pages: int = 60
    # Page texts the caller already extracted (off the event loop, with the page limit applied):
    # PDF connectors use them instead of extracting again.
    pdf_pages: tuple[str, ...] | None = None


class StatementConnector(Protocol):
    code: ClassVar[str]
    label: ClassVar[str]
    account_kind: ClassVar[AccountKind]
    institution: ClassVar[str | None]
    MATCH_POLICY: ClassVar[MatchPolicy]

    def sniff(self, filename: str, head: bytes) -> float:
        """Confidence 0..1 that this connector reads the file."""
        ...

    def parse(self, data: bytes, options: ParseOptions) -> list[ParsedStatement]: ...


class LiveConnector(Protocol):
    code: ClassVar[str]
    sources: ClassVar[tuple[str, ...]]  # `LiveEvent.source` values this connector produces
    account_kind: ClassVar[AccountKind]  # kind of account its events belong to
    institution: ClassVar[str | None]
    MATCH_POLICY: ClassVar[MatchPolicy]
    parser_version: ClassVar[int]  # stored with each notification; bump when patterns change
    mail_senders: ClassVar[tuple[str, ...]]  # default From addresses, overridable in settings

    def parse_mail(self, msg: RawMessage) -> LiveEvent | None: ...

    def parse_push(self, payload: PushPayload) -> LiveEvent | None:
        """May raise `NotSupported` (no push format) or `NotificationIgnored` (recognised, but
        not a ledger event, for example a declined payment). Returns None when not understood."""
        ...
