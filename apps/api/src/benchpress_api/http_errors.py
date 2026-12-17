"""The single place where domain errors become HTTP responses."""

from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from benchpress_api.errors import (
    BodyTimeout,
    CheckProblem,
    Conflict,
    CsrfInvalid,
    DomainError,
    Forbidden,
    HashingBusy,
    InvalidCredentials,
    InvalidDataset,
    InvalidPrompt,
    InvalidProviderKey,
    InvalidRun,
    NotAuthenticated,
    NotFound,
    PayloadTooLarge,
    ProviderKeyCheckFailed,
    ProviderKeyChecksBusy,
    ProviderKeyRejected,
    RateLimited,
    ReauthenticationRequired,
    RetryLater,
    UploadsBusy,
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
    (InvalidDataset, 422),
    (InvalidPrompt, 422),
    (InvalidRun, 422),
    (InvalidProviderKey, 422),
    (ProviderKeyRejected, 422),
    (ProviderKeyCheckFailed, 502),
    (PayloadTooLarge, 413),
    (BodyTimeout, 408),
    (RateLimited, 429),
    (HashingBusy, 503),
    (UploadsBusy, 503),
    (ProviderKeyChecksBusy, 503),
)


def status_for(error: DomainError) -> int:
    for error_type, status in STATUS_BY_ERROR:
        if isinstance(error, error_type):
            return status
    return 400


async def domain_error_handler(_request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, DomainError)
    body: dict[str, Any] = {"code": exc.code}
    if isinstance(exc, WeakPassword | InvalidDataset | InvalidPrompt) or (
        isinstance(exc, CheckProblem) and exc.reason is not None
    ):
        body["reason"] = exc.reason
    headers = {"Retry-After": str(exc.retry_after)} if isinstance(exc, RetryLater) else None
    return JSONResponse(status_code=status_for(exc), content={"error": body}, headers=headers)


async def validation_error_handler(_request: Request, exc: Exception) -> JSONResponse:
    """FastAPI's 422 body without the submitted values.

    The default echoes each invalid value as `input`, which puts passwords and tokens
    that failed validation (too long, wrong type) into responses, and from there into
    front-end error reports, proxies and HAR files. Same shape otherwise.
    """
    assert isinstance(exc, RequestValidationError)
    errors = [
        {key: value for key, value in error.items() if key != "input"}
        for error in jsonable_encoder(exc.errors())
    ]
    return JSONResponse(status_code=422, content={"detail": errors})


def install(app: FastAPI) -> None:
    app.add_exception_handler(DomainError, domain_error_handler)
    app.add_exception_handler(RequestValidationError, validation_error_handler)
