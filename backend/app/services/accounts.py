"""Account balances (plan A.2), computed from the ledger and never stored.

- booked balance    = `opening_balance` + sum of `booked` transactions
- available balance = booked balance + sum of `pending` transactions
- card owed         = minus the available balance of a card account (purchases are negative,
                      payments positive)

`void` rows count nowhere. `compute_account_balance` is the available balance: the single number
the dashboard overview and the agent summary show, so the two cannot diverge.
"""

from datetime import timedelta
from decimal import Decimal

from sqlalchemy import and_, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.money import ZERO, normalize_iso_currency, quantize_to, to_decimal
from app.models.account import Account
from app.models.ledger import Transaction
from app.services import card_statements
from app.services.user_time import user_today

# The HTTP API keeps its historical account type labels while the schema uses
# `accounts.kind` (bank|card|broker|cash).
_API_TYPE_LABELS = {"card": "credit_card", "broker": "brokerage"}


def api_account_type(kind: str) -> str:
    return _API_TYPE_LABELS.get(kind, kind)


class AccountNotFoundError(Exception):
    def __init__(self, account_id: str):
        self.account_id = account_id
        super().__init__(f"Account not found: {account_id}")


async def _sum(db: AsyncSession, user_id: str, account_id: str, statuses: tuple[str, ...]) -> Decimal:
    result = await db.execute(
        select(func.coalesce(func.sum(Transaction.amount), 0)).where(
            and_(
                Transaction.user_id == user_id,
                Transaction.account_id == account_id,
                Transaction.status.in_(statuses),
            )
        )
    )
    return to_decimal(result.scalar())


async def booked_balance(db: AsyncSession, user_id: str, account: Account) -> Decimal:
    """`opening_balance` (0 when unknown) plus every booked transaction."""
    return (account.opening_balance or ZERO) + await _sum(db, user_id, account.id, ("booked",))


async def available_balance(db: AsyncSession, user_id: str, account: Account) -> Decimal:
    """The booked balance plus pending transactions (what is really left to spend)."""
    return (account.opening_balance or ZERO) + await _sum(db, user_id, account.id, ("booked", "pending"))


async def compute_account_balance(db: AsyncSession, user_id: str, account: Account) -> Decimal:
    """The balance shown for an account: available balance (booked plus pending)."""
    return await available_balance(db, user_id, account)


async def card_owed(db: AsyncSession, user_id: str, account: Account) -> dict[str, Decimal]:
    """What is owed on a card: purchases minus payments, exact. `owed_pending` is the part that comes
    from pending purchases (not yet booked by the issuer); `owed_confirmed` is the rest, so
    `owed = owed_confirmed + owed_pending`. A derived payment (a bill the bank paid whose card CSV is
    not imported yet) already counts as a payment. `owed_estimated` is the part of `owed_pending` whose
    amount is only an estimate (a foreign-currency notification waiting for its statement line)."""
    owed = -await available_balance(db, user_id, account)
    pending = select(func.coalesce(func.sum(Transaction.amount), 0)).where(
        Transaction.user_id == user_id,
        Transaction.account_id == account.id,
        Transaction.status == "pending",
        Transaction.kind == "regular",
    )
    pending_purchases = to_decimal((await db.execute(pending)).scalar())
    estimated = to_decimal((await db.execute(pending.where(Transaction.amount_estimated))).scalar())
    return {
        "owed": owed,
        "owed_pending": -pending_purchases,
        "owed_confirmed": owed + pending_purchases,
        "owed_estimated": -estimated,
    }


async def get_accounts(db: AsyncSession, user_id: str) -> list[Account]:
    result = await db.execute(
        select(Account).where(Account.user_id == user_id).order_by(Account.name, Account.id)
    )
    return list(result.scalars().all())


async def currency_map(db: AsyncSession, user_id: str) -> dict[str, str]:
    """Account id -> currency, for lists whose rows name an account but not its currency."""
    rows = await db.execute(select(Account.id, Account.currency).where(Account.user_id == user_id))
    return {account_id: currency for account_id, currency in rows.all()}


async def get_credit_card_accounts(db: AsyncSession, user_id: str) -> list[Account]:
    result = await db.execute(select(Account).where(and_(Account.user_id == user_id, Account.kind == "card")))
    return list(result.scalars().all())


async def get_account(db: AsyncSession, user_id: str, account_id: str) -> Account:
    result = await db.execute(
        select(Account).where(and_(Account.id == account_id, Account.user_id == user_id))
    )
    account = result.scalar_one_or_none()
    if not account:
        raise AccountNotFoundError(account_id)
    return account


async def update_settlement_patterns(
    db: AsyncSession, user_id: str, account_id: str, patterns: list[str] | None
) -> Account:
    """Set (or clear, with None/[]) the issuer-match keywords for a credit_card account. Patterns
    are lower-cased and stripped for case-insensitive matching in the settlement code; debits that
    are already imported are scanned for bills with the new patterns."""
    account = await get_account(db, user_id, account_id)
    if account.kind != "card":
        raise ValueError("settlement_patterns can only be set on credit_card accounts")
    return await card_statements.configure_settlement(db, user_id, account_id, patterns=patterns)


async def set_account_balance(
    db: AsyncSession, user_id: str, account_id: str, balance: Decimal
) -> tuple[Decimal | None, Account]:
    """Correct the account so its booked balance equals `balance` (for example after comparing
    with the bank). Only the opening balance moves: no transactions are invented. Returns
    (previous booked balance, account); raises AccountNotFoundError for an unknown or foreign id."""
    account = await get_account(db, user_id, account_id)
    previous = await booked_balance(db, user_id, account)
    booked_sum = await _sum(db, user_id, account.id, ("booked",))
    account.opening_balance = quantize_to(to_decimal(balance), "0.01") - booked_sum
    account.opening_balance_source = "manual"  # a person's balance: statements never overwrite it
    first_booked = (
        await db.execute(
            select(func.min(Transaction.booking_date)).where(
                Transaction.user_id == user_id,
                Transaction.account_id == account.id,
                Transaction.status == "booked",
            )
        )
    ).scalar()
    account.opening_balance_date = (
        first_booked - timedelta(days=1) if first_booked else await user_today(db, user_id)
    )
    await db.commit()
    await db.refresh(account)
    return previous, account


async def list_accounts_with_balances(db: AsyncSession, user_id: str) -> list[dict]:
    """Every account with its computed (anchor-aware) balance: the
    "what accounts exist and what do they hold" view shared by the dashboard
    and the agent surface."""
    from app.services.portfolio.account_values import broker_values  # late: valuation imports this package

    accounts = await get_accounts(db, user_id)
    from app.services import paid_in
    from app.services.user_time import user_today

    broker_value = await broker_values(db, user_id, [a.id for a in accounts if a.kind == "broker"])
    held_tracks = await paid_in.tracks(db, user_id)
    today = await user_today(db, user_id)
    out = []
    for acct in accounts:
        held = None
        booked = await booked_balance(db, user_id, acct)
        balance = await available_balance(db, user_id, acct)
        if acct.id in held_tracks:  # a pension-like account: what was paid in, or the value entered
            booked = balance = held_tracks[acct.id].value_on(today)
            held = paid_in.figures(held_tracks[acct.id], today)
        elif acct.kind == "broker":  # holdings at market plus cash; no positions means no value yet
            booked = balance = broker_value.get(acct.id) or Decimal(0)
        owed = await card_owed(db, user_id, acct) if acct.kind == "card" else None
        out.append(
            {
                "id": acct.id,
                "name": acct.name,
                "type": api_account_type(acct.kind),
                "currency": acct.currency,
                "balance": balance,
                "booked_balance": booked,
                "available_balance": balance,
                "owed": owed["owed"] if owed else None,
                "owed_pending": owed["owed_pending"] if owed else None,
                "owed_confirmed": owed["owed_confirmed"] if owed else None,
                "owed_estimated": owed["owed_estimated"] if owed else None,
                "settlement_account_id": acct.settlement_account_id,
                "reconciled_through": acct.reconciled_through.isoformat()
                if acct.reconciled_through
                else None,
                "balance_date": acct.opening_balance_date.isoformat() if acct.opening_balance_date else None,
                "settlement_patterns": acct.settlement_patterns,
                "held": held,
            }
        )
    return out


class AccountInvalidError(Exception):
    """The details of a new account are not acceptable; the message is safe to show."""


class AccountExistsError(Exception):
    """An account with this name or IBAN exists already."""


async def create_account(
    db: AsyncSession,
    user_id: str,
    *,
    name: str,
    kind: str,
    currency: str,
    iban: str | None = None,
    opening_balance: Decimal | None = None,
) -> Account:
    """Add a bank or cash account by hand and flush; the caller audits and commits. An opening balance
    is the owner's own figure (source `manual`, so a statement never overwrites it)."""
    if kind not in ("bank", "cash"):
        raise AccountInvalidError("Only bank and cash accounts can be added by hand.")
    clean = name.strip()
    if not clean:
        raise AccountInvalidError("The account needs a name.")
    try:
        code = normalize_iso_currency(currency)
    except ValueError as exc:
        raise AccountInvalidError(str(exc)) from None
    normalized_iban = None
    if iban and iban.strip():
        from app.services import qr_bill  # the IBAN mod 97 check lives with the QR-bill checks

        normalized_iban = "".join(iban.split()).upper()
        if not qr_bill.iban_valid(normalized_iban):
            raise AccountInvalidError("That IBAN is not valid (check the digits).")
    account = Account(user_id=user_id, name=clean, kind=kind, currency=code, iban=normalized_iban)
    if opening_balance is not None:
        account.opening_balance = quantize_to(opening_balance, "0.01")
        account.opening_balance_date = await user_today(db, user_id)
        account.opening_balance_source = "manual"
    try:
        async with db.begin_nested():  # a savepoint, so a duplicate leaves the session usable
            db.add(account)
            await db.flush()
    except IntegrityError:
        raise AccountExistsError(clean) from None
    return account
