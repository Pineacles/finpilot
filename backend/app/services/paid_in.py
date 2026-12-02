"""Accounts that hold money the user cannot see a market value for (a pension fund): value = paid in.

A broker account with an IBAN and no positions is valued by what was sent to it, summed from the
transfer lines that carry its IBAN (`investments.link_account` marks them). Each payment raises the
value on its own day. When the user enters a real value (a manual balance observation) it replaces
the paid-in figure from its date on, later payments add to it, and performance is value minus
paid in. Nothing here commits.
"""

import bisect
import datetime as dt
from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Invalid
from app.core.money import ZERO, quantize_to
from app.models.account import Account, BalanceObservation
from app.models.enums import ObservationSource, TransactionKind
from app.models.ledger import Transaction
from app.models.portfolio import StockPosition
from app.services.ownership import get_owned

BASIS_PAID_IN = "paid_in"
BASIS_ENTERED = "entered"


@dataclass
class Track:
    """One account's value over time."""

    account_id: str
    payments: list[tuple[dt.date, Decimal]] = field(default_factory=list)  # sorted, positive
    entered: list[tuple[dt.date, Decimal]] = field(default_factory=list)  # sorted manual values

    def paid_in(self, day: dt.date | None = None) -> Decimal:
        return sum((a for d, a in self.payments if day is None or d <= day), ZERO)

    def value_on(self, day: dt.date) -> Decimal:
        i = bisect.bisect_right([d for d, _ in self.entered], day) - 1
        if i < 0:
            return self.paid_in(day)
        when, value = self.entered[i]
        return value + sum((a for d, a in self.payments if when < d <= day), ZERO)

    def basis(self, day: dt.date) -> str:
        return BASIS_ENTERED if self.entered and self.entered[0][0] <= day else BASIS_PAID_IN

    def performance(self, day: dt.date) -> Decimal:
        """Value minus what was paid in: zero until a real value was entered."""
        return self.value_on(day) - self.paid_in(day)


def figures(track: Track, day: dt.date) -> dict:
    """What the account card shows: value, paid in, and (once a real value exists) gain and return %."""
    value, paid, basis = track.value_on(day), track.paid_in(day), track.basis(day)
    gain = value - paid if basis == BASIS_ENTERED else None
    pct = quantize_to(gain / paid * 100, "0.01") if gain is not None and paid > 0 else None
    return {"basis": basis, "value": value, "paid_in": paid, "gain": gain, "return_pct": pct}


async def tracks(db: AsyncSession, user_id: str) -> dict[str, Track]:
    """Account id -> Track for every broker account that has an IBAN and no positions."""
    held = select(StockPosition.account_id).where(StockPosition.user_id == user_id)
    accounts = (
        (
            await db.execute(
                select(Account).where(
                    Account.user_id == user_id,
                    Account.kind == "broker",
                    Account.iban.is_not(None),
                    Account.archived_at.is_(None),
                    Account.id.not_in(held),
                )
            )
        )
        .scalars()
        .all()
    )
    out: dict[str, Track] = {}
    day = func.coalesce(Transaction.booking_date, Transaction.date)
    for acct in accounts:
        track = Track(acct.id)
        rows = await db.execute(
            select(day, func.sum(-Transaction.amount))
            .where(
                Transaction.user_id == user_id,
                func.upper(Transaction.counterparty_iban) == (acct.iban or "").upper(),
                Transaction.kind == TransactionKind.TRANSFER.value,
                Transaction.status != "void",
                Transaction.amount < 0,
            )
            .group_by(day)
            .order_by(day)
        )
        track.payments = [(d, Decimal(a)) for d, a in rows.all()]
        obs = await db.execute(
            select(BalanceObservation.observed_at, BalanceObservation.balance)
            .where(
                BalanceObservation.account_id == acct.id,
                BalanceObservation.source == ObservationSource.MANUAL.value,
            )
            .order_by(BalanceObservation.observed_at)
        )
        track.entered = [(when.date(), bal) for when, bal in obs.all()]
        out[acct.id] = track
    return out


async def record_value(
    db: AsyncSession, user_id: str, account_id: str, value: Decimal, on: dt.date
) -> BalanceObservation:
    """The user states what the account is worth on `on`; it replaces the paid-in figure from then."""
    account = await get_owned(db, Account, user_id, account_id)
    if account.kind != "broker" or account.id not in await tracks(db, user_id):
        raise Invalid("Only a pension or other paid-in account takes an entered value")
    if value < 0:
        raise Invalid("A value cannot be negative")
    obs = BalanceObservation(
        user_id=user_id,
        account_id=account.id,
        observed_at=dt.datetime(on.year, on.month, on.day, 12, tzinfo=dt.UTC),
        balance=quantize_to(value, "0.01"),
        source=ObservationSource.MANUAL.value,
    )
    db.add(obs)
    await db.flush()
    return obs
