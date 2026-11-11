"""Exception handlers shared by the app."""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from app.core.crypto import EncryptionNotConfigured


async def _encryption_not_configured(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(
        status_code=503,
        content={"detail": "Secrets cannot be stored: the server has no TOKEN_ENCRYPTION_KEY configured"},
    )


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)  # type: ignore[arg-type]
    app.add_exception_handler(EncryptionNotConfigured, _encryption_not_configured)
