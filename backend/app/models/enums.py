"""Closed value sets stored as varchar plus a CHECK constraint (not Postgres ENUMs)."""

from enum import StrEnum


class SessionState(StrEnum):
    MFA_PENDING = "mfa_pending"
    ACTIVE = "active"


class AgentScope(StrEnum):
    READ = "read"
    WRITE = "write"
    INGEST = "ingest"


class ActorKind(StrEnum):
    USER = "user"
    AGENT = "agent"
    INGEST = "ingest"
    CLI = "cli"
    SYSTEM = "system"


class AccountKind(StrEnum):
    BANK = "bank"
    CARD = "card"
    BROKER = "broker"
    CASH = "cash"


class ObservationSource(StrEnum):
    STATEMENT_OPEN = "statement_open"
    STATEMENT_CLOSE = "statement_close"
    NOTIFICATION = "notification"
    MANUAL = "manual"


class TransactionStatus(StrEnum):
    PENDING = "pending"
    BOOKED = "booked"
    VOID = "void"


class TransactionKind(StrEnum):
    REGULAR = "regular"
    TRANSFER = "transfer"
    SETTLEMENT = "settlement"
    ADJUSTMENT = "adjustment"


class CategorySource(StrEnum):
    RULE = "rule"
    MERCHANT = "merchant"
    HISTORY = "history"
    CLASSIFIER = "classifier"
    AI = "ai"
    AGENT = "agent"
    USER = "user"
    TRIP = "trip"  # set by confirming a trip
    CARD = "card"  # the card issuer's own category printed on the statement line


class NotesSource(StrEnum):
    """Who wrote a transaction's notes. Only `user` and `agent` count as an edit by a person."""

    USER = "user"
    AGENT = "agent"
    SYSTEM = "system"


class OpeningBalanceSource(StrEnum):
    """Where an account's opening balance came from: a person set it, or a statement implied it."""

    MANUAL = "manual"
    DERIVED = "derived"


class BatchStatus(StrEnum):
    RECEIVED = "received"
    COMMITTED = "committed"
    FAILED = "failed"


class Reconciliation(StrEnum):
    NOT_APPLICABLE = "not_applicable"
    UNVERIFIED = "unverified"  # lines import fine, but nothing independent confirms completeness
    BALANCED = "balanced"
    MISMATCH = "mismatch"
    GAP = "gap"


class NotificationStatus(StrEnum):
    PENDING_CREATED = "pending_created"
    MATCHED = "matched"
    LINKED_BOOKED = "linked_booked"
    DUPLICATE = "duplicate"
    UNPARSED = "unparsed"
    UNROUTED = "unrouted"
    IGNORED = "ignored"


class CardStatementStatus(StrEnum):
    MATCHED = "matched"
    MISMATCH = "mismatch"
    MANUAL = "manual"


class CategoryType(StrEnum):
    INCOME = "income"
    EXPENSE = "expense"
    TRANSFER = "transfer"


class MatchField(StrEnum):
    DESCRIPTION = "description"
    MERCHANT_RAW = "merchant_raw"
    COUNTERPARTY_NAME = "counterparty_name"
    COUNTERPARTY_IBAN = "counterparty_iban"


class MatchType(StrEnum):
    CONTAINS = "contains"
    EQUALS = "equals"
    PREFIX = "prefix"
    REGEX = "regex"


class RuleAuthor(StrEnum):
    USER = "user"
    AGENT = "agent"
    SYSTEM = "system"


class BudgetPeriod(StrEnum):
    WEEKLY = "weekly"
    MONTHLY = "monthly"
    YEARLY = "yearly"


class Frequency(StrEnum):
    WEEKLY = "weekly"
    MONTHLY = "monthly"
    QUARTERLY = "quarterly"
    YEARLY = "yearly"


class SubscriptionStatus(StrEnum):
    """The owner's decision about a detected subscription. A subscription with no decision is a suggestion."""

    CONFIRMED = "confirmed"
    IGNORED = "ignored"
    CANCELLED = "cancelled"


class QrBillStatus(StrEnum):
    OPEN = "open"
    PAID = "paid"


class TradeType(StrEnum):
    BUY = "buy"
    SELL = "sell"
    DIVIDEND = "dividend"
    FEE = "fee"
    DEPOSIT = "deposit"
    WITHDRAWAL = "withdrawal"
    INTEREST = "interest"


class SnapshotWriter(StrEnum):
    JOB = "job"
    MANUAL = "manual"


class JobStatus(StrEnum):
    RUNNING = "running"
    OK = "ok"
    FAILED = "failed"
    SKIPPED = "skipped"


def in_list(column: str, enum: type[StrEnum], *, nullable: bool = False) -> str:
    """SQL text of `column IN ('a', 'b', ...)` for a CHECK constraint."""
    values = ", ".join(f"'{member.value}'" for member in enum)
    prefix = f"{column} IS NULL OR " if nullable else ""
    return f"{prefix}{column} IN ({values})"
