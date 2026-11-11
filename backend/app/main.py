import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from app.api.endpoints import (
    agent,
    agent_keys,
    auth,
    categorize,
    csv_import,
    dashboard,
    docs,
    finance,
    health,
    merchants,
    portfolio,
    portfolio_sharing,
    stats,
    sync,
    transactions,
    user_settings,
    watchlist,
)
from app.core.config import settings
from app.core.ratelimit import limiter
from app.services.gmail_scheduler import (
    start_scheduler as start_gmail_scheduler,
)
from app.services.gmail_scheduler import (
    stop_scheduler as stop_gmail_scheduler,
)

logger = logging.getLogger(__name__)


def _validate_settings() -> None:
    """Raise a clear error at startup if critical settings are misconfigured."""
    if not settings.TOKEN_ENCRYPTION_KEY.strip():
        logger.warning(
            "TOKEN_ENCRYPTION_KEY is empty: Gmail, AI and agent credentials "
            "are stored in plaintext in the database. Set a Fernet key to encrypt them."
        )


@asynccontextmanager
async def lifespan(app: FastAPI):
    _validate_settings()
    start_gmail_scheduler()
    yield
    stop_gmail_scheduler()


# Disable interactive API docs in production (set ENVIRONMENT=production in .env to activate)
_docs_url = None if settings.ENVIRONMENT == "production" else "/docs"
_redoc_url = None if settings.ENVIRONMENT == "production" else "/redoc"

app = FastAPI(
    title="FinPilot",
    description="Finance & Stock Dashboard API",
    version="0.1.0",
    lifespan=lifespan,
    docs_url=_docs_url,
    redoc_url=_redoc_url,
)

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

app.include_router(health.router)
app.include_router(auth.router)
app.include_router(agent_keys.router)
app.include_router(dashboard.router)
app.include_router(portfolio.router)
app.include_router(sync.router)
app.include_router(transactions.router)
app.include_router(finance.router)
app.include_router(agent.router)
app.include_router(user_settings.router)
app.include_router(stats.router)
app.include_router(csv_import.router)
app.include_router(categorize.router)
app.include_router(merchants.router)
app.include_router(docs.router)
app.include_router(portfolio_sharing.public_router)
app.include_router(watchlist.router)
