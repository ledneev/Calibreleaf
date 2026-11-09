"""Typed domain errors raised by the service layer.

They carry a stable machine-readable `code` and know nothing about HTTP; the mapping
to status codes lives in `benchpress_api.http_errors`.
"""

from typing import ClassVar


class DomainError(Exception):
    code: ClassVar[str] = "domain_error"


class NotFound(DomainError):
    code = "not_found"


class Conflict(DomainError):
    code = "conflict"
