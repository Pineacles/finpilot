"""Ownership checks for ids that arrive from a client.

Every id a client sends (account, category, merchant, transaction, ...) must be
verified to belong to the calling user before it is used. A foreign id and an
unknown id are indistinguishable: both raise `NotOwnedError`, which the API
turns into a 404 (never 403, which would reveal that the id exists for someone
else). The database also enforces ownership with composite foreign keys, so a
missed check shows up as an IntegrityError: fix it with a check here, do not
catch the error.

A malformed id (not a uuid) cannot match a row, so it is "not found" too.
"""

from collections.abc import Iterable
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


class NotOwnedError(HTTPException):
    """The id does not exist or belongs to another user.

    An HTTPException subclass so every router, UI or agent, answers 404 without
    each one catching it; services and tests can still catch it by type.
    """

    def __init__(self, label: str, obj_id: object = None):
        self.label = label
        self.obj_id = obj_id
        super().__init__(status_code=404, detail=f"{label} not found")


def _label(model: type) -> str:
    return getattr(model, "__name__", "Object")


async def get_owned[T](db: AsyncSession, model: type[T], user_id: str, obj_id: str | None) -> T:
    """Return the `model` row with this id owned by `user_id`, else raise NotOwnedError."""
    if obj_id is None:
        raise NotOwnedError(_label(model), obj_id)
    m: Any = model
    row = (await db.execute(select(m).where(m.id == obj_id, m.user_id == user_id))).scalar_one_or_none()
    if row is None:
        raise NotOwnedError(_label(model), obj_id)
    return row


async def check_owned(db: AsyncSession, model: type, user_id: str, obj_id: str | None) -> None:
    """Like `get_owned`, but an absent (None) id is allowed and nothing is returned."""
    if obj_id is not None:
        await get_owned(db, model, user_id, obj_id)


async def get_owned_many[T](db: AsyncSession, model: type[T], user_id: str, ids: Iterable[str]) -> list[T]:
    """Return the rows for all ids; raise NotOwnedError if any id is foreign or unknown."""
    wanted = list(dict.fromkeys(ids))
    if not wanted:
        return []
    m: Any = model
    rows = list((await db.execute(select(m).where(m.id.in_(wanted), m.user_id == user_id))).scalars().all())
    if len(rows) != len(wanted):
        raise NotOwnedError(_label(model))
    return rows
