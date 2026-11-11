"""Estimated account-currency amounts for live card notifications in a foreign currency.

A card notification that says "EUR 20.00 at ..." on a CHF card does not tell what the issuer will
book. The ledger still wants the purchase right away, so the row gets an ESTIMATE:

    estimate = original amount * stored exchange rate * (1 + markup)      (money out)
    estimate = original amount * stored exchange rate * (1 - markup)      (a refund)

rounded to the minor unit of the account currency. The markup (a user setting,
`fx_estimate_markup_percent`, default 1.75 percent) stands for the fee a card issuer adds on foreign
purchases; it is a rough estimate ONLY. The original amount and currency stay the facts of the row,
and the statement line replaces the estimate with the booked amount (`ingest/apply.py`).

The rate comes from the `quotes` table (the pair symbol `EURCHF=X`, or the reverse pair inverted).
A stored rate younger than `FRESH_FOR` is used as it is. Otherwise the rate is fetched through the
existing market client (`services.market.currency.get_fx_rate`) with a timeout and stored; that
network call is made by `ensure_rate`, which the live ingest awaits BEFORE it takes any advisory
lock. When the fetch fails, a stored rate up to `STALE_AFTER` old is still a real rate and is used;
without any rate there is no estimate (a rate is never invented).

Pure helpers (`plan_amount`, `estimate_amount`) have no I/O.
"""

from __future__ import annotations

import asyncio
import datetime as dt
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from sqlalchemy.ext.asyncio import AsyncSession

from app.connectors.base import LiveEvent
from app.core.money import quantum
from app.models.portfolio import Quote
from app.services import settings as settings_svc
from app.services.market import currency as market_currency
from app.services.market.quote_store import is_recent, load_quotes, store_quote

SETTING_KEY = "fx_estimate_markup_percent"
DEFAULT_MARKUP_PERCENT = Decimal("1.75")
MAX_MARKUP_PERCENT = Decimal(20)
FRESH_FOR = dt.timedelta(hours=24)
STALE_AFTER = dt.timedelta(days=7)
FETCH_TIMEOUT_SECONDS = 5.0
REASON_NO_RATE = "no exchange rate"
_HUNDRED = Decimal(100)
_RATE_Q = Decimal("0.00000001")


@dataclass(frozen=True, slots=True)
class FxRate:
    """`rate` converts one unit of `source` into `target` (before any markup)."""

    source: str
    target: str
    rate: Decimal
    markup_percent: Decimal


@dataclass(frozen=True, slots=True)
class AmountPlan:
    """What the ledger row gets: `amount` is signed, in the account currency."""

    amount: Decimal
    original_amount: Decimal | None
    original_currency: str | None
    estimated: bool
    fx_rate: Decimal | None  # account units per original unit (with the markup when estimated)


def needs_rate(event: LiveEvent, account_currency: str) -> bool:
    """The event must be converted: a foreign amount and no statement of the account-currency amount."""
    if not event.currency or event.amount is None:
        return False
    account = account_currency.upper()
    if event.currency.upper() == account:
        return False
    return not (event.second_amount is not None and (event.second_currency or "").upper() == account)


def estimate_amount(
    original: Decimal, rate: Decimal, markup_percent: Decimal, account_currency: str
) -> tuple[Decimal, Decimal]:
    """(signed estimate in the account currency, effective rate). The markup makes a purchase dearer
    and a refund smaller. Rounded half up to the account currency's minor unit."""
    factor = _HUNDRED + markup_percent if original < 0 else _HUNDRED - markup_percent
    effective = (rate * factor / _HUNDRED).quantize(_RATE_Q, rounding=ROUND_HALF_UP)
    amount = (original * rate * factor / _HUNDRED).quantize(quantum(account_currency), rounding=ROUND_HALF_UP)
    return amount, effective


def plan_amount(event: LiveEvent, account_currency: str, fx: FxRate | None) -> AmountPlan | None:
    """The amount facts of the row for `event` on an account in `account_currency`, or None when a
    conversion is needed and no rate is at hand. Needs `event.amount`."""
    assert event.amount is not None
    account = account_currency.upper()
    currency = (event.currency or account).upper()
    second = (event.second_currency or "").upper()
    if currency == account:
        if event.second_amount is not None and second and second != account:
            sign = -1 if event.amount < 0 else 1
            return AmountPlan(event.amount, sign * event.second_amount, second, False, None)
        return AmountPlan(event.amount, None, None, False, None)
    if event.second_amount is not None and second == account:
        sign = -1 if event.amount < 0 else 1
        booked = sign * event.second_amount
        return AmountPlan(booked, event.amount, currency, False, _stated_rate(booked, event.amount))
    if fx is None or fx.source != currency or fx.target != account:
        return None
    amount, effective = estimate_amount(event.amount, fx.rate, fx.markup_percent, account)
    return AmountPlan(amount, event.amount, currency, True, effective)


def _stated_rate(booked: Decimal, original: Decimal) -> Decimal | None:
    if original == 0:
        return None
    return (booked / original).quantize(_RATE_Q, rounding=ROUND_HALF_UP)


async def markup_percent(db: AsyncSession, user_id: str) -> Decimal:
    """The user's estimate markup, clamped to 0..20 percent; unset or unreadable means the default."""
    raw = (await settings_svc.get_setting(db, user_id, SETTING_KEY)).strip()
    if not raw:
        return DEFAULT_MARKUP_PERCENT
    try:
        value = Decimal(raw.replace(",", "."))
    except InvalidOperation:
        return DEFAULT_MARKUP_PERCENT
    if not value.is_finite():
        return DEFAULT_MARKUP_PERCENT
    return min(max(value, Decimal(0)), MAX_MARKUP_PERCENT)


def _pair(source: str, target: str) -> str:
    return f"{source}{target}=X"


async def stored_rate(db: AsyncSession, source: str, target: str, *, max_age: dt.timedelta) -> Decimal | None:
    """A stored rate (direct pair, or the reverse pair inverted) younger than `max_age`."""
    direct, reverse = _pair(source, target), _pair(target, source)
    rows = await load_quotes(db, {direct, reverse})
    for symbol, invert in ((direct, False), (reverse, True)):
        row: Quote | None = rows.get(symbol)
        if row is None or row.price <= 0:
            continue
        if not is_recent(row.fetched_at, max_age.total_seconds()):
            continue
        return Decimal(1) / row.price if invert else row.price
    return None


async def _fetch(source: str, target: str) -> Decimal | None:
    """One network fetch through the market client, bounded by a timeout. None on any failure."""
    try:
        rate = await asyncio.wait_for(
            market_currency.get_fx_rate(source, target), timeout=FETCH_TIMEOUT_SECONDS
        )
    except Exception:  # a timeout included; the market client logs its own failures; never fatal here
        return None
    return rate if rate is not None and rate > 0 else None


async def ensure_rate(db: AsyncSession, user_id: str, source: str, target: str) -> FxRate | None:
    """The rate for `source` -> `target` with the user's markup, or None when none can be obtained.

    MUST be awaited before any advisory lock is taken: it may wait on the network."""
    markup = await markup_percent(db, user_id)
    source, target = source.upper(), target.upper()
    rate = await stored_rate(db, source, target, max_age=FRESH_FOR)
    if rate is None:
        fetched = await _fetch(source, target)
        if fetched is not None:
            await store_quote(db, _pair(source, target), {"price": fetched, "currency": target})
            rate = fetched
        else:
            rate = await stored_rate(db, source, target, max_age=STALE_AFTER)
    if rate is None:
        return None
    return FxRate(source=source, target=target, rate=rate, markup_percent=markup)
