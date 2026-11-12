"""Shared pieces of the agent routers: the explicit scope dependencies and the paging parameters."""

import datetime as dt
import re
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.agent import agent_read, agent_write
from app.core.database import get_db
from app.core.errors import Invalid
from app.services.agent import limits
from app.services.agent.context import AgentContext

Db = Annotated[AsyncSession, Depends(get_db)]
Read = Annotated[AgentContext, Depends(agent_read)]
Write = Annotated[AgentContext, Depends(agent_write)]


@dataclass(frozen=True, slots=True)
class PageParams:
    limit: int
    offset: int


def page_params(
    limit: Annotated[
        int, Query(ge=1, le=limits.MAX_PAGE_SIZE, description="Page size, at most 200")
    ] = limits.DEFAULT_PAGE_SIZE,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
) -> PageParams:
    return PageParams(limit=limit, offset=offset)


Paging = Annotated[PageParams, Depends(page_params)]


_MONTH = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")


def parse_month(text: str) -> dt.date:
    """`2026-03` as the first day of that month; `Invalid` (400) for anything else."""
    match = _MONTH.match(text)
    if match is None:
        raise Invalid("month must look like 2026-03")
    return dt.date(int(match.group(1)), int(match.group(2)), 1)
