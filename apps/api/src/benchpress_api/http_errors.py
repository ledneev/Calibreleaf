"""The single place where domain errors become HTTP responses."""

from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from benchpress_api.errors import (
    Conflict,
    CsrfInvalid,
    DomainError,
    Forbidden,
    HashingBusy,
    InvalidCredentials,
    NotAuthenticated,
    NotFound,
    RateLimited,
    ReauthenticationRequired,
    RetryLater,
    WeakPassword,
)

# Checked in order, so subclasses must come before their bases.
STATUS_BY_ERROR: tuple[tuple[type[DomainError], int], ...] = (
    (NotAuthenticated, 401),
    (InvalidCredentials, 401),
    (CsrfInvalid, 403),
    (ReauthenticationRequired, 403),
    (Forbidden, 403),
    (NotFound, 404),
    (Conflict, 409),
    (WeakPassword, 422),
    (RateLimited, 429),
    (HashingBusy, 503),
)


def status_for(error: DomainError) -> int:
    for error_type, status in STATUS_BY_ERROR:
        if isinstance(error, error_type):
            return status
    return 400


async def domain_error_handler(_request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, DomainError)
    body: dict[str, Any] = {"code": exc.code}
    if isinstance(exc, WeakPassword):
        body["reason"] = exc.reason
    headers = {"Retry-After": str(exc.retry_after)} if isinstance(exc, RetryLater) else None
    return JSONResponse(status_code=status_for(exc), content={"error": body}, headers=headers)


def install(app: FastAPI) -> None:
    app.add_exception_handler(DomainError, domain_error_handler)
