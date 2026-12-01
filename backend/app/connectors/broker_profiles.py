"""Column profiles for broker transaction exports, as data (pure).

A profile lists header aliases per field. Headers are compared ignoring case, spaces and
punctuation ("Trade Date", "trade_date" and "TRADEDATE" are the same), and the first alias
that matches a header wins, so list the preferred column first. A real file that uses other
names is supported by adding aliases here: no code changes.

The Saxo workbook (Transactions, Trades and Bookings sheets) is read by `broker_saxo`; the
aliases come from the broker's export vocabulary (transaction id, trade
date, booked amount, instrument symbol "SYMBOL:exchange", ISIN, instrument and account
currency, commission). They were NOT checked against a real file; unknown headers fail with
the list of headers found, which is what to add.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.connectors.broker_events import EventKind

FIELDS = (
    "date",
    "type",
    "symbol",
    "isin",
    "name",
    "quantity",
    "price",
    "instrument_currency",
    "amount",
    "account_currency",
    "fees",
    "external_ref",
    "instrument_type",
)
REQUIRED = ("date", "type")

# Row type text -> kind, first match wins. "trade" and "cash" are decided by the sign.
TYPE_RULES: tuple[tuple[str, str], ...] = (
    (r"corporate action|split|merger|spin.?off|rights|stock dividend|name change|isin change"
     r"|conversion of shares|(security|share|stock|position|asset) transfer|free of payment|delivery|reorg", "corporate_action"),
    (r"currency conversion|fx (trade|conversion|transfer)|currency exchange|exchange of currenc|forex", "fx_conversion"),
    (r"withholding|tax|commission|fee|charge|levy|stamp|custody|cost", "fee"),
    (r"dividend|distribution|coupon", "dividend"),
    (r"interest", "interest"),
    (r"^(buy|bought|purchase|acquisition)\b|\bbuy\b", "buy"),
    (r"^(sell|sold|sale|redemption)\b|\bsell\b", "sell"),
    (r"deposit|cash in\b|incoming|top.?up|funding|cash transfer in", "deposit"),
    (r"withdraw|cash out\b|outgoing|payout|cash transfer out", "withdrawal"),
    (r"^(trade|order|execution|fill|transaction)$", "trade"),
    (r"cash amount|cash transfer|cash balance|transfer|payment", "cash"),
)  # fmt: skip

DEFAULT_DATE_FORMATS = (
    "%Y-%m-%d",
    "%d-%b-%Y",
    "%d.%m.%Y",
    "%d/%m/%Y",
    "%d-%m-%Y",
    "%Y/%m/%d",
    "%Y-%m-%d %H:%M:%S",
    "%d-%b-%Y %H:%M:%S",
    "%d.%m.%Y %H:%M:%S",
    "%d/%m/%Y %H:%M:%S",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%d.%m.%Y %H:%M",
)


def norm_header(text: object) -> str:
    """Header comparison key: lower case, letters and digits only."""
    return re.sub(r"[^a-z0-9]", "", str(text).lower())


class BrokerProfile(BaseModel, frozen=True):
    code: str  # stored as the `source` of every imported row; keep it stable
    label: str
    aliases: dict[str, tuple[str, ...]]
    date_formats: tuple[str, ...] = DEFAULT_DATE_FORMATS
    decimal_separator: Literal[".", ","] = "."
    type_map: dict[str, str] = Field(default_factory=dict)  # exact raw type (any case) -> kind
    type_rules: tuple[tuple[str, str], ...] = TYPE_RULES

    @field_validator("aliases")
    @classmethod
    def _known_fields(cls, value: dict[str, tuple[str, ...]]) -> dict[str, tuple[str, ...]]:
        unknown = set(value) - set(FIELDS)
        if unknown:
            raise ValueError(f"unknown field(s): {', '.join(sorted(unknown))}")
        return value


SAXO_TRANSACTIONS = BrokerProfile(
    code="saxo_transactions",
    label="Saxo transactions export (Excel or CSV)",
    aliases={
        "date": ("Trade Date", "Transaction Date", "Booking Date", "Date", "Trade Time", "Execution Date",
                 "Booked", "Value Date"),
        "type": ("Event", "Transaction Type", "Type", "Booking Type", "Event Type", "Action", "Buy/Sell",
                 "Trade Type", "Direction", "Transaction"),
        "symbol": ("Instrument Symbol", "Symbol", "Ticker", "Instrument Code", "Instrument"),
        "isin": ("ISIN", "Instrument ISIN", "ISIN Code"),
        "name": ("Instrument Description", "Instrument Name", "Description", "Security Name", "Name",
                 "Instrument"),
        "quantity": ("Quantity", "Qty", "Shares", "Units", "Number of Shares", "Trade Quantity",
                     "Filled Quantity", "Nominal", "Traded Quantity"),
        "price": ("Price", "Trade Price", "Execution Price", "Unit Price", "Average Price", "Price per Share"),
        "instrument_currency": ("Instrument Currency", "Trade Currency", "Price Currency", "Instrument Ccy",
                                "Currency", "Currency Code", "Ccy"),
        "amount": ("Booked Amount Account Currency", "Booked Amount", "Amount Account Currency",
                   "Cash Amount", "Net Amount", "Total Amount", "Settlement Amount", "Net Cash", "Amount",
                   "Value"),
        "account_currency": ("Account Currency", "Booked Currency", "Settlement Currency", "Account Ccy",
                             "Cash Currency", "Currency"),
        "fees": ("Commission", "Commissions", "Total Commission", "Trade Commission", "Fees", "Fee",
                 "Total Fees", "Total Costs", "Costs", "Charges"),
        "external_ref": ("Transaction ID", "Trade ID", "Booking ID", "Posting ID", "Reference ID",
                         "Reference", "Order ID", "Tran ID", "Ticket", "ID"),
        "instrument_type": ("Saxo Instrument Type", "Instrument Type"),
    },
)  # fmt: skip

PROFILES: dict[str, BrokerProfile] = {SAXO_TRANSACTIONS.code: SAXO_TRANSACTIONS}
MAPPED_CODE = "mapped_export"


class BrokerMapping(BaseModel, frozen=True):
    """The generic mode: the user says which column holds which field."""

    columns: dict[str, str]  # field -> header text as it appears in the file
    date_format: str | None = None  # strptime pattern; None tries the common formats
    decimal_separator: Literal[".", ","] = "."
    type_map: dict[str, str] = Field(default_factory=dict)  # raw type text -> kind
    account_currency: str | None = None

    @model_validator(mode="after")
    def _valid(self) -> BrokerMapping:
        unknown = set(self.columns) - set(FIELDS)
        if unknown:
            raise ValueError(f"unknown field(s): {', '.join(sorted(unknown))}")
        missing = [f for f in REQUIRED if not self.columns.get(f)]
        if missing:
            raise ValueError(f"map at least: {', '.join(missing)}")
        kinds = {k.value for k in EventKind} | {"trade", "cash"}
        bad = sorted(v for v in self.type_map.values() if v not in kinds)
        if bad:
            raise ValueError(f"unknown kind(s) in type_map: {', '.join(bad)}")
        return self


def profile_from_mapping(mapping: BrokerMapping) -> BrokerProfile:
    return BrokerProfile(
        code=MAPPED_CODE,
        label="Mapped export",
        aliases={f: (c,) for f, c in mapping.columns.items() if c},
        date_formats=(mapping.date_format,) if mapping.date_format else DEFAULT_DATE_FORMATS,
        decimal_separator=mapping.decimal_separator,
        type_map={k.strip().lower(): v for k, v in mapping.type_map.items()},
    )
