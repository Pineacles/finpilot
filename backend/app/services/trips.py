"""Trips: detect runs of foreign-currency payments, let the owner confirm them, keep them apart.

A trip candidate is a run of at least `MIN_PAYMENTS` payments in one foreign currency whose purchase
dates are at most `MAX_GAP_DAYS` apart. Online shops in USD or EUR spread over a year have gaps far
longer than that and never form a trip. Nothing is confirmed automatically: `create_trip` is the
owner's decision.

A confirmed trip moves its transactions to the Travel category (`category_source` "trip"), remembers
what each had before and, unless the trip is set to count, takes them out of the everyday figures
(`stats.counts_in_flow`). Removing the trip restores the previous category of every row the owner has
not changed by hand since.
"""

from __future__ import annotations

import datetime as dt
from collections import defaultdict
from decimal import Decimal
from typing import Any

from sqlalchemy import and_, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Invalid, NotFound
from app.core.money import ZERO, to_decimal
from app.models.categorization import Category
from app.models.enums import CategorySource, TransactionKind, TransactionStatus
from app.models.ledger import Transaction
from app.models.trips import Trip
from app.services import defaults

MIN_PAYMENTS = 5
MAX_GAP_DAYS = 3
MAX_TRIP_DAYS = 120

COUNTRY = {
    "KRW": "Korea",
    "JPY": "Japan",
    "USD": "USA",
    "EUR": "Europe",
    "GBP": "UK",
    "HKD": "Hong Kong",
    "CNY": "China",
    "TWD": "Taiwan",
    "THB": "Thailand",
    "SGD": "Singapore",
    "VND": "Vietnam",
    "IDR": "Indonesia",
    "MYR": "Malaysia",
    "PHP": "Philippines",
    "AUD": "Australia",
    "NZD": "New Zealand",
    "CAD": "Canada",
    "MXN": "Mexico",
    "TRY": "Turkey",
    "AED": "UAE",
    "INR": "India",
    "CZK": "Czechia",
    "PLN": "Poland",
    "HUF": "Hungary",
    "DKK": "Denmark",
    "SEK": "Sweden",
    "NOK": "Norway",
    "ISK": "Iceland",
}
MONTH = [
    "",
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
]


def default_name(currency: str, start: dt.date) -> str:
    return f"{COUNTRY.get(currency, currency)}, {MONTH[start.month]} {start.year}"


def _foreign():
    return and_(
        Transaction.original_currency.is_not(None),
        Transaction.original_currency != Transaction.currency,
    )


def _live():
    return and_(
        Transaction.kind == TransactionKind.REGULAR.value,
        Transaction.status != TransactionStatus.VOID.value,
    )


def cluster(
    days: list[tuple[dt.date, Decimal, str]], *, min_payments: int = MIN_PAYMENTS, max_gap: int = MAX_GAP_DAYS
):
    """Runs of (date, chf, id) with gaps of at most `max_gap` days and at least `min_payments` entries."""
    runs: list[list[tuple[dt.date, Decimal, str]]] = []
    for item in sorted(days, key=lambda x: x[0]):
        if runs and (item[0] - runs[-1][-1][0]).days <= max_gap:
            runs[-1].append(item)
        else:
            runs.append([item])
    return [r for r in runs if len(r) >= min_payments]


async def detect_candidates(db: AsyncSession, user_id: str) -> list[dict[str, Any]]:
    """Read-only: trip candidates among the payments no trip owns yet, newest first."""
    rows = (
        await db.execute(
            select(Transaction.id, Transaction.date, Transaction.amount, Transaction.original_currency).where(
                Transaction.user_id == user_id, _live(), _foreign(), Transaction.trip_id.is_(None)
            )
        )
    ).all()
    by_currency: dict[str, list[tuple[dt.date, Decimal, str]]] = defaultdict(list)
    for tid, day, amount, cur in rows:
        by_currency[cur].append((day, to_decimal(amount), tid))
    out = []
    for cur, items in by_currency.items():
        for run in cluster(items):
            start, end = run[0][0], run[-1][0]
            out.append(
                {
                    "currency": cur,
                    "country": COUNTRY.get(cur, cur),
                    "start_date": start,
                    "end_date": end,
                    "count": len(run),
                    "total": -sum((x[1] for x in run), ZERO),
                    "suggested_name": default_name(cur, start),
                    "transaction_ids": [x[2] for x in run],
                }
            )
    return sorted(out, key=lambda c: c["start_date"], reverse=True)


async def preview(
    db: AsyncSession, user_id: str, start: dt.date, end: dt.date, currency: str | None
) -> list[dict[str, Any]]:
    """The payments between two dates a trip could take: the foreign ones in `currency` are the trip's
    core (`core` true); the rest (flights, hotels billed in CHF) are listed so the owner can add them."""
    _check_dates(start, end)
    rows = (
        await db.execute(
            select(Transaction)
            .where(
                Transaction.user_id == user_id,
                _live(),
                Transaction.trip_id.is_(None),
                Transaction.date >= start,
                Transaction.date <= end,
            )
            .order_by(Transaction.date, Transaction.created_at)
        )
    ).scalars()
    return [
        {
            "id": t.id,
            "date": t.date,
            "merchant": t.merchant,
            "amount": to_decimal(t.amount),
            "currency": t.currency,
            "original_amount": t.original_amount,
            "original_currency": t.original_currency,
            "core": bool(currency) and t.original_currency == currency and t.original_currency != t.currency,
        }
        for t in rows
    ]


def _check_dates(start: dt.date, end: dt.date) -> None:
    if end < start:
        raise Invalid("The trip ends before it starts")
    if (end - start).days > MAX_TRIP_DAYS:
        raise Invalid(f"A trip can be at most {MAX_TRIP_DAYS} days long")


async def _travel_id(db: AsyncSession, user_id: str) -> str:
    row = (
        await db.execute(select(Category.id).where(Category.user_id == user_id, Category.name == "Travel"))
    ).scalar_one_or_none()
    if row is None:
        await defaults.seed_defaults(db, user_id)
        row = (
            await db.execute(
                select(Category.id).where(Category.user_id == user_id, Category.name == "Travel")
            )
        ).scalar_one()
    return row


async def _get_trip(db: AsyncSession, user_id: str, trip_id: str) -> Trip:
    trip = (
        await db.execute(select(Trip).where(Trip.id == trip_id, Trip.user_id == user_id))
    ).scalar_one_or_none()
    if trip is None:
        raise NotFound("Trip not found")
    return trip


async def add_transactions(db: AsyncSession, user_id: str, trip: Trip, ids: list[str]) -> int:
    """Put the owner's own rows (foreign ids are ignored) into the trip. Returns how many moved."""
    if not ids:
        return 0
    travel = await _travel_id(db, user_id)
    rows = (
        (
            await db.execute(
                select(Transaction).where(
                    Transaction.user_id == user_id, Transaction.id.in_(ids), Transaction.trip_id.is_(None)
                )
            )
        )
        .scalars()
        .all()
    )
    for t in rows:
        t.trip_prev_category_id = t.category_id
        t.trip_prev_category_source = t.category_source
        t.trip_id = trip.id
        t.category_id = travel
        t.category_source = CategorySource.TRIP.value
    await db.flush()
    return len(rows)


async def remove_transactions(
    db: AsyncSession, user_id: str, trip: Trip, ids: list[str] | None = None
) -> int:
    """Take rows out of the trip (all of them when `ids` is None). A row whose category still is the
    trip's own gets its previous category back; one the owner changed by hand keeps what they chose."""
    travel = await _travel_id(db, user_id)
    cond = [Transaction.user_id == user_id, Transaction.trip_id == trip.id]
    if ids is not None:
        cond.append(Transaction.id.in_(ids))
    rows = (await db.execute(select(Transaction).where(*cond))).scalars().all()
    for t in rows:
        if t.category_source == CategorySource.TRIP.value and t.category_id == travel:
            t.category_id = t.trip_prev_category_id
            t.category_source = t.trip_prev_category_source
        t.trip_id = None
        t.trip_prev_category_id = None
        t.trip_prev_category_source = None
    await db.flush()
    return len(rows)


async def create_trip(
    db: AsyncSession,
    user_id: str,
    *,
    name: str,
    start: dt.date,
    end: dt.date,
    transaction_ids: list[str],
    count_in_averages: bool = False,
) -> dict[str, Any]:
    _check_dates(start, end)
    name = name.strip()
    if not name:
        raise Invalid("A trip needs a name")
    trip = Trip(
        user_id=user_id, name=name, start_date=start, end_date=end, count_in_averages=count_in_averages
    )
    db.add(trip)
    await db.flush()
    await add_transactions(db, user_id, trip, transaction_ids)
    await db.commit()
    return await trip_detail(db, user_id, trip.id)


async def update_trip(
    db: AsyncSession,
    user_id: str,
    trip_id: str,
    *,
    name: str | None = None,
    start: dt.date | None = None,
    end: dt.date | None = None,
    count_in_averages: bool | None = None,
) -> dict[str, Any]:
    trip = await _get_trip(db, user_id, trip_id)
    new_start, new_end = start or trip.start_date, end or trip.end_date
    _check_dates(new_start, new_end)
    if name is not None:
        if not name.strip():
            raise Invalid("A trip needs a name")
        trip.name = name.strip()
    trip.start_date, trip.end_date = new_start, new_end
    if count_in_averages is not None:
        trip.count_in_averages = count_in_averages
    await db.commit()
    return await trip_detail(db, user_id, trip.id)


async def change_transactions(
    db: AsyncSession, user_id: str, trip_id: str, *, add: list[str], remove: list[str]
) -> dict[str, Any]:
    trip = await _get_trip(db, user_id, trip_id)
    await remove_transactions(db, user_id, trip, remove)
    await add_transactions(db, user_id, trip, add)
    await db.commit()
    return await trip_detail(db, user_id, trip.id)


async def delete_trip(db: AsyncSession, user_id: str, trip_id: str) -> int:
    """Removes the trip and restores its transactions. Returns how many were released."""
    trip = await _get_trip(db, user_id, trip_id)
    n = await remove_transactions(db, user_id, trip)
    await db.execute(delete(Trip).where(Trip.id == trip.id, Trip.user_id == user_id))
    await db.commit()
    return n


async def _summary(db: AsyncSession, user_id: str, trip: Trip) -> dict[str, Any]:
    spend = func.coalesce(func.sum(-Transaction.amount), 0)
    count, total = (
        await db.execute(
            select(func.count(), spend).where(
                Transaction.user_id == user_id, Transaction.trip_id == trip.id, _live()
            )
        )
    ).one()
    days = (trip.end_date - trip.start_date).days + 1
    total = to_decimal(total)
    prev = Transaction.trip_prev_category_id
    cats = (
        await db.execute(
            select(Category.name, spend.label("s"))
            .select_from(Transaction)
            .outerjoin(Category, and_(Category.id == prev, Category.user_id == user_id))
            .where(Transaction.user_id == user_id, Transaction.trip_id == trip.id, _live())
            .group_by(Category.name)
            .order_by(spend.desc())
            .limit(6)
        )
    ).all()
    return {
        "id": trip.id,
        "name": trip.name,
        "start_date": trip.start_date,
        "end_date": trip.end_date,
        "count_in_averages": trip.count_in_averages,
        "count": count,
        "total": total,
        "days": days,
        "per_day": (total / days).quantize(Decimal("0.01")) if days else ZERO,
        "top_categories": [{"name": n or "Uncategorised", "total": to_decimal(s)} for n, s in cats],
    }


async def list_trips(db: AsyncSession, user_id: str) -> list[dict[str, Any]]:
    trips = (
        (await db.execute(select(Trip).where(Trip.user_id == user_id).order_by(Trip.start_date.desc())))
        .scalars()
        .all()
    )
    return [await _summary(db, user_id, t) for t in trips]


async def trip_detail(db: AsyncSession, user_id: str, trip_id: str) -> dict[str, Any]:
    trip = await _get_trip(db, user_id, trip_id)
    out = await _summary(db, user_id, trip)
    rows = (
        (
            await db.execute(
                select(Transaction)
                .where(Transaction.user_id == user_id, Transaction.trip_id == trip.id)
                .order_by(Transaction.date, Transaction.created_at)
            )
        )
        .scalars()
        .all()
    )
    out["transactions"] = [
        {
            "id": t.id,
            "date": t.date,
            "merchant": t.merchant,
            "amount": to_decimal(t.amount),
            "currency": t.currency,
            "original_amount": t.original_amount,
            "original_currency": t.original_currency,
        }
        for t in rows
    ]
    return out
