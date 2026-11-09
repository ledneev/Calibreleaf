"""The single place where domain errors become HTTP responses."""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from benchpress_api.errors import Conflict, DomainError, NotFound

# Checked in order, so subclasses must come before their bases.
STATUS_BY_ERROR: tuple[tuple[type[DomainError], int], ...] = (
    (NotFound, 404),
    (Conflict, 409),
)


def status_for(error: DomainError) -> int:
    for error_type, status in STATUS_BY_ERROR:
        if isinstance(error, error_type):
            return status
    return 400


async def domain_error_handler(_request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, DomainError)
    return JSONResponse(status_code=status_for(exc), content={"error": {"code": exc.code}})


def install(app: FastAPI) -> None:
    app.add_exception_handler(DomainError, domain_error_handler)
