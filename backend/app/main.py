import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.endpoints import (
    agent_keys,
    auth,
    cards,
    cashflow_forecast,
    categorize,
    connectors,
    csv_import,
    dashboard,
    docs,
    export,
    finance,
    health,
    imports,
    ingest,
    loans,
    merchants,
    names,
    portfolio,
    portfolio_holdings,
    portfolio_import,
    portfolio_sharing,
    qr_bills,
    review,
    stats,
    subscriptions,
    sync,
    transactions,
    transfers,
    trips,
    user_settings,
    watchlist,
    weekly_recap,
)
from app.api.endpoints.agent import router as agent_router
from app.core.body_limit import BodyLimitMiddleware
from app.core.config import settings
from app.core.errors import register_error_handlers
from app.core.headers import SecurityHeadersMiddleware
from app.core.ratelimit import limiter

logger = logging.getLogger(__name__)


def _log_startup_warnings() -> None:
    """Settings are validated when `Settings()` is built (refuses to start); log what is merely risky."""
    for message in settings.startup_warnings():
        logger.warning(message)


@asynccontextmanager
async def lifespan(app: FastAPI):
    _log_startup_warnings()
    runner = None
    if settings.JOBS_ENABLED:
        from app.jobs.runner import build_default_runner

        runner = build_default_runner()
        runner.start()
    app.state.runner = runner
    yield
    if runner is not None:
        await runner.stop()


def create_app(environment: str | None = None) -> FastAPI:
    """Build the app. Interactive docs and the OpenAPI schema exist only in development."""
    development = (environment or settings.ENVIRONMENT) == "development"
    app = FastAPI(
        title="FinPilot",
        description="Self-hosted personal finance API",
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/docs" if development else None,
        redoc_url="/redoc" if development else None,
        openapi_url="/openapi.json" if development else None,
    )

    app.state.limiter = limiter
    register_error_handlers(app)
    # Added first = inner: the 413 it answers still gets the security headers.
    app.add_middleware(BodyLimitMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)

    app.include_router(health.router)
    app.include_router(auth.router)
    app.include_router(agent_keys.router)
    app.include_router(dashboard.router)
    app.include_router(portfolio.router)
    app.include_router(portfolio_holdings.router)
    app.include_router(portfolio_import.router)
    app.include_router(sync.router)
    app.include_router(transactions.router)
    app.include_router(transfers.router)
    app.include_router(finance.router)
    app.include_router(agent_router)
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
    app.include_router(trips.router)
    app.include_router(loans.router)
    app.include_router(names.router)
    app.include_router(export.router)
    app.include_router(subscriptions.router)
    app.include_router(cashflow_forecast.router)
    app.include_router(qr_bills.router)
    app.include_router(weekly_recap.router)
    app.include_router(docs.router)
    app.include_router(portfolio_sharing.public_router)
    app.include_router(watchlist.router)
    return app


app = create_app()
