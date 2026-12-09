"""The agent API (`/api/agent`): thin routers over the same services the dashboard uses.

Every route names its scope with `agent_read` or `agent_write` (see `app.api.deps.agent`); a router
here parses input, calls one service function and shapes the answer, and never touches the database.
"""

from fastapi import APIRouter

from app.api.endpoints.agent import (
    accounts,
    cards,
    categories,
    imports,
    meta,
    planning,
    portfolio,
    review,
    rules,
    summary,
    transactions,
)

router = APIRouter(prefix="/api/agent")
for _module in (
    summary,
    transactions,
    categories,
    rules,
    review,
    accounts,
    cards,
    imports,
    planning,
    portfolio,
    meta,
):
    router.include_router(_module.router)

# Advisor tools (recurring payments, goals, loan scenarios, portfolio depth, net worth, signals).
from app.api.endpoints.agent import goals, insights, loans, recurring

for _advisor_module in (recurring, goals, loans, insights):
    router.include_router(_advisor_module.router)
