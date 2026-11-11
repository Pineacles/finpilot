"""Exception handlers shared by the app."""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from app.core.crypto import EncryptionNotConfigured


class DomainError(Exception):
    """A request the application refuses on business grounds. The message is safe to show.

    Subclasses pick the HTTP status; services raise them, the handler below answers.
    """

    status_code = 400

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class Invalid(DomainError):
    """The input cannot be processed (bad file, wrong currency, ambiguous account)."""

    status_code = 400


class Unprocessable(DomainError):
    """The request is well formed but contradicts itself (for example the chosen account and the
    statement's own IBAN)."""

    status_code = 422


class NotFound(DomainError):
    status_code = 404


class Conflict(DomainError):
    status_code = 409


async def _domain_error(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, DomainError)
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})


async def _encryption_not_configured(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(
        status_code=503,
        content={"detail": "Secrets cannot be stored: the server has no TOKEN_ENCRYPTION_KEY configured"},
    )


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)  # type: ignore[arg-type]
    app.add_exception_handler(EncryptionNotConfigured, _encryption_not_configured)
    app.add_exception_handler(DomainError, _domain_error)
