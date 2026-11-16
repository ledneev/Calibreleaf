"""packages/api-client/error-codes.json lists every error code the API can answer.

The codes are not in the OpenAPI schema, so this file is the web app's only source for
them; the web test checks that each code has a user-facing message.
"""

import inspect
import json
from pathlib import Path

from benchpress_api import errors
from benchpress_api.security import csrf

CODES_FILE = Path(__file__).resolve().parents[3] / "packages" / "api-client" / "error-codes.json"

# Answered outside DomainError: FetchMetadataMiddleware writes this body itself.
MIDDLEWARE_CODES = {"cross_site_request"}


def _domain_codes() -> set[str]:
    # Only classes of benchpress_api.errors that set their own code: test modules define
    # throwaway subclasses, and abstract bases (DomainError, RetryLater) are never raised.
    return {
        cls.__dict__["code"]
        for _, cls in inspect.getmembers(errors, inspect.isclass)
        if issubclass(cls, errors.DomainError)
        and cls.__module__ == errors.__name__
        and cls is not errors.DomainError
        and "code" in cls.__dict__
    }


def test_the_codes_file_lists_exactly_the_codes_the_api_answers() -> None:
    listed = json.loads(CODES_FILE.read_text(encoding="utf-8"))["codes"]
    assert len(listed) == len(set(listed)), "duplicate code in error-codes.json"
    assert set(listed) == _domain_codes() | MIDDLEWARE_CODES


def test_the_middleware_code_is_real() -> None:
    assert '"cross_site_request"' in inspect.getsource(csrf)
