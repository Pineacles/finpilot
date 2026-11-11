"""Shared column types for the ORM models.

Money and quantity columns are NUMERIC in the database (see revival plan A) and
are read back as `Decimal`. Sessions use `expire_on_commit=False`, so code must
quantize to the column scale (`app.core.money.quantize_to`) before assigning, or an
object would hold a value the database rounded differently.
"""

import datetime as dt
import uuid
from typing import Any

from sqlalchemy import CHAR, Dialect, ForeignKeyConstraint, Numeric, TypeDecorator, Uuid, func

from app.core.clock import utcnow
from app.core.config import settings

_NIL_UUID = str(uuid.UUID(int=0))


class _LookupUuid(TypeDecorator[str]):
    """Uuid used only for values compared against an id column.

    A value that is not a valid uuid (a ticker, a hand-typed id) cannot match any
    row, so it is bound as the nil uuid instead of raising a database error. Rows
    never carry the nil uuid, so such a lookup simply finds nothing, exactly as it
    did when ids were free-form strings.
    """

    impl = Uuid(as_uuid=False)
    cache_ok = True

    def process_bind_param(self, value: Any, dialect: Dialect) -> str | None:
        if value is None:
            return None
        try:
            return str(uuid.UUID(str(value)))
        except ValueError:
            return _NIL_UUID


class IdType(TypeDecorator[str]):
    """Native Postgres uuid; Python sees plain strings so existing code keeps working.

    Writes are strict (a malformed id is an error); comparisons are lenient, see `_LookupUuid`.
    """

    impl = Uuid(as_uuid=False)
    cache_ok = True

    def coerce_compared_value(self, op: Any, value: Any) -> TypeDecorator[str]:
        return _LookupUuid()


UUID = IdType()

MONEY = Numeric(14, 2)
QTY = Numeric(20, 8)
PRICE = Numeric(18, 6)
RATE = Numeric(18, 8)
CONFIDENCE = Numeric(4, 3)
PERCENT = Numeric(9, 4)

CURRENCY = CHAR(3)

NOW = func.now()


def new_id() -> str:
    return str(uuid.uuid4())


def now_utc() -> dt.datetime:
    return utcnow()


def default_timezone() -> str:
    """Python-side default for the user timezone column (`APP_TIMEZONE` setting)."""
    return settings.APP_TIMEZONE


def default_currency() -> str:
    """Python-side default for currency columns (`DEFAULT_CURRENCY` setting)."""
    return settings.DEFAULT_CURRENCY


def owned_fk(
    column: str,
    target: str,
    *,
    ondelete: str = "CASCADE",
    use_alter: bool = False,
    name: str | None = None,
) -> ForeignKeyConstraint:
    """Composite FK `(column, user_id) -> target(id, user_id)`.

    A row can only point at a row of the same owner, so ownership is enforced by the
    database. `target` needs a unique index on `(id, user_id)`. With a NULL `column`
    the constraint is not checked (MATCH SIMPLE). SET NULL clears only `column`, never
    `user_id` (Postgres 15+).
    """
    action = f"SET NULL ({column})" if ondelete == "SET NULL" else ondelete
    return ForeignKeyConstraint(
        [column, "user_id"],
        [f"{target}.id", f"{target}.user_id"],
        ondelete=action,
        use_alter=use_alter,
        name=name,
    )
