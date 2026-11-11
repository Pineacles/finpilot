"""Shared column types for the ORM models.

Money and quantity columns are NUMERIC in the database (see revival plan A).
They are read back as floats (`asdecimal=False`) for now because the services
still do float arithmetic; the money and time package switches these to
Decimal in one place.
"""

import datetime as dt
import uuid
from typing import Any

from sqlalchemy import CHAR, Dialect, Numeric, TypeDecorator, Uuid, func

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

MONEY = Numeric(14, 2, asdecimal=False)
QTY = Numeric(20, 8, asdecimal=False)
PRICE = Numeric(18, 6, asdecimal=False)
RATE = Numeric(18, 8, asdecimal=False)

CURRENCY = CHAR(3)

NOW = func.now()


def new_id() -> str:
    return str(uuid.uuid4())


def now_utc() -> dt.datetime:
    return dt.datetime.now(dt.UTC)
