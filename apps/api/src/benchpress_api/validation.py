"""Field types for user-supplied identity data, shared by the CLI and (later) the API."""

import unicodedata
from typing import Annotated

from pydantic import AfterValidator, StringConstraints

from benchpress_api.repositories.users import normalize_email


def _no_invisible(value: str) -> str:
    # Control (Cc) and format (Cf) characters: NUL fails in Postgres, newlines and bidi
    # overrides (U+202E) let a stored name look like something else when displayed.
    if any(unicodedata.category(c) in ("Cc", "Cf") for c in value):
        raise ValueError("contains control or invisible characters")
    return value


def _no_invisible_except_line_breaks(value: str) -> str:
    # Free text may span lines; other control and format characters are refused as in
    # names (bidi overrides, NUL).
    if any(unicodedata.category(c) in ("Cc", "Cf") and c not in "\n\t" for c in value):
        raise ValueError("contains control or invisible characters")
    return value


def _email_shape(value: str) -> str:
    value = normalize_email(value)
    local, at, domain = value.partition("@")
    labels = domain.split(".")
    if (
        not (at and local)
        or "@" in domain
        or any(c.isspace() for c in value)
        or len(labels) < 2
        or not all(labels)
    ):
        raise ValueError("not an e-mail address")
    return value


# Normalized (strip + lower), as stored in users.email. Shape check only: whether the
# address exists is not checked until e-mail confirmation (ADR-0004).
Email = Annotated[
    str,
    StringConstraints(min_length=3, max_length=320),
    AfterValidator(_no_invisible),
    AfterValidator(_email_shape),
]

# A name shown to other users (organization, later project and dataset names).
DisplayName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=200),
    AfterValidator(_no_invisible),
]

# Free text shown to other users (project description). Line breaks and tabs allowed.
Description = Annotated[
    str,
    StringConstraints(strip_whitespace=True, max_length=2000),
    AfterValidator(_no_invisible_except_line_breaks),
]

# A dataset column (a key of an item object).
ColumnName = Annotated[
    str,
    StringConstraints(min_length=1, max_length=100),
    AfterValidator(_no_invisible),
]


def check_column_name(value: str) -> str:
    """The rules of `ColumnName`, for code that validates items without pydantic.

    Raises ValueError. Dataset items are checked by hand so that a large invalid upload
    fails at its first problem instead of collecting one error per value.
    """
    if not 1 <= len(value) <= 100:
        raise ValueError("column name must be 1-100 characters")
    return _no_invisible(value)
