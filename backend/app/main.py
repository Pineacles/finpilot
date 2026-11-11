import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.endpoints import (
    agent,
    agent_keys,
    auth,
    cards,
    categorize,
    connectors,
    csv_import,
    dashboard,
    docs,
    finance,
    health,
    imports,
    ingest,
    merchants,
    portfolio,
    portfolio_import,
    portfolio_sharing,
    review,
    stats,
    sync,
    transactions,
    user_settings,
    watchlist,
)
from app.core.config import settings
from app.core.errors import register_error_handlers
from app.core.headers import SecurityHeadersMiddleware
from app.core.ratelimit import limiter
from app.services.gmail_scheduler import (
    start_scheduler as start_gmail_scheduler,
)
from app.services.gmail_scheduler import (
    stop_scheduler as stop_gmail_scheduler,
)

logger = logging.getLogger(__name__)


def _log_startup_warnings() -> None:
    """Settings are validated when `Settings()` is built (refuses to start); log what is merely risky."""
    for message in settings.startup_warnings():
        logger.warning(message)


@asynccontextmanager
async def lifespan(app: FastAPI):
    _log_startup_warnings()
    start_gmail_scheduler()
    runner = None
    if settings.JOBS_ENABLED:
        from app.jobs.runner import build_default_runner

        runner = build_default_runner()
        runner.start()
    app.state.runner = runner
    yield
    if runner is not None:
        await runner.stop()
    stop_gmail_scheduler()


def create_app(environment: str | None = None) -> FastAPI:
    """Build the app. Interactive docs and the OpenAPI schema exist only in development."""
    development = (environment or settings.ENVIRONMENT) == "development"
    app = FastAPI(
        title="FinPilot",
        description="Finance & Stock Dashboard API",
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/docs" if development else None,
        redoc_url="/redoc" if development else None,
        openapi_url="/openapi.json" if development else None,
    )

    app.state.limiter = limiter
    register_error_handlers(app)
    app.add_middleware(SecurityHeadersMiddleware)

    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(agent_keys.router)
    app.include_router(dashboard.router)
    app.include_router(portfolio.router)
    app.include_router(portfolio_import.router)
    app.include_router(sync.router)
    app.include_router(transactions.router)
    app.include_router(finance.router)
    app.include_router(agent.router)
    app.include_router(user_settings.router)
    app.include_router(stats.router)
    app.include_router(csv_import.router)
    app.include_router(imports.router)
    app.include_router(ingest.router)
    app.include_router(connectors.router)
    app.include_router(review.router)
    app.include_router(cards.router)
    app.include_router(categorize.router)
    app.include_router(merchants.router)
    app.include_router(docs.router)
    app.include_router(portfolio_sharing.public_router)
    app.include_router(watchlist.router)
    return app


app = create_app()
