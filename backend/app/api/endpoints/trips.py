"""Trips: candidates found in the ledger, confirmed by the owner, with their own summary."""

import datetime as dt

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.auth import get_current_user
from app.core.database import get_db
from app.models.user import User
from app.schemas.trips import (
    TripCandidate,
    TripCreate,
    TripDetail,
    TripPreviewRow,
    TripSummary,
    TripTransactions,
    TripUpdate,
)
from app.services import trips

router = APIRouter(prefix="/api/dashboard/trips", tags=["trips"])


@router.get("/candidates", response_model=list[TripCandidate])
async def candidates(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Runs of foreign-currency payments that look like a trip. Nothing is confirmed by asking."""
    return await trips.detect_candidates(db, user.id)


@router.get("/preview", response_model=list[TripPreviewRow])
async def preview(
    start: dt.date,
    end: dt.date,
    currency: str | None = Query(default=None, max_length=3),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """The payments between two dates, to pick what a trip takes (flights and hotels around it)."""
    return await trips.preview(db, user.id, start, end, currency)


@router.get("", response_model=list[TripSummary])
async def list_trips(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await trips.list_trips(db, user.id)


@router.post("", response_model=TripDetail)
async def create_trip(
    body: TripCreate, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    return await trips.create_trip(
        db,
        user.id,
        name=body.name,
        start=body.start_date,
        end=body.end_date,
        transaction_ids=body.transaction_ids,
        count_in_averages=body.count_in_averages,
    )


@router.get("/{trip_id}", response_model=TripDetail)
async def get_trip(trip_id: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    return await trips.trip_detail(db, user.id, trip_id)


@router.patch("/{trip_id}", response_model=TripDetail)
async def update_trip(
    trip_id: str, body: TripUpdate, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    return await trips.update_trip(
        db,
        user.id,
        trip_id,
        name=body.name,
        start=body.start_date,
        end=body.end_date,
        count_in_averages=body.count_in_averages,
    )


@router.post("/{trip_id}/transactions", response_model=TripDetail)
async def change_transactions(
    trip_id: str,
    body: TripTransactions,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    return await trips.change_transactions(db, user.id, trip_id, add=body.add, remove=body.remove)


@router.delete("/{trip_id}")
async def delete_trip(
    trip_id: str, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    released = await trips.delete_trip(db, user.id, trip_id)
    return {"status": "deleted", "released": released}
