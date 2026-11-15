"""Field types for user-supplied identity data, shared by the CLI and the API.

Names and text shown to other users are normalized to NFC, so two spellings of the same
characters (composed and decomposed) are one name for uniqueness and display, and must
not contain characters that hide or fake what is shown:
- control (Cc) and format (Cf): NUL fails in Postgres, bidi overrides (U+202E) reorder text;
- line and paragraph separators (Zl, Zp): a line break inside a single-line name;
- characters that render blank although they are letters or symbols (`_BLANK`).
Lookalikes from other scripts (Latin A vs Cyrillic U+0410) are out of scope.
"""

import unicodedata
from typing import Annotated

from pydantic import AfterValidator, StringConstraints

from benchpress_api.repositories.users import normalize_email

_FORBIDDEN_CATEGORIES = frozenset({"Cc", "Cf", "Zl", "Zp"})
# Letters and symbols that display as nothing (security review of PR #12, L2).
_BLANK = frozenset({"ㅤ", "⠀"})  # Hangul filler, Braille pattern blank


def _visible(value: str, allowed: str = "") -> str:
    """NFC-normalize and refuse hidden or faking characters (module docstring)."""
    value = unicodedata.normalize("NFC", value)
    for c in value:
        if c in allowed:
            continue
        if unicodedata.category(c) in _FORBIDDEN_CATEGORIES or c in _BLANK:
            raise ValueError("contains control, invisible or blank characters")
    return value


def _visible_text(value: str) -> str:
    # Free text may span lines: line feeds and tabs are allowed, nothing else above.
    return _visible(value, allowed="\n\t")


def _no_invisible(value: str) -> str:
    # E-mail addresses: control and format characters only, no normalization (the
    # address is matched as typed, lowercased).
    if any(unicodedata.category(c) in ("Cc", "Cf") for c in value):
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

# A name shown to other users (organization, project and dataset names).
DisplayName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=200),
    AfterValidator(_visible),
]

# Free text shown to other users (project description). Line breaks and tabs allowed.
Description = Annotated[
    str,
    StringConstraints(strip_whitespace=True, max_length=2000),
    AfterValidator(_visible_text),
]


def check_column_name(value: str) -> str:
    """Normalize a dataset column name (a key of an item) or raise ValueError.

    NFC, surrounding whitespace removed, 1-100 characters, the rules of names. Returns
    the name to store: two keys that normalize to the same name are the same column.
    Dataset items are checked by hand, not by pydantic, so that a large invalid upload
    fails at its first problem instead of collecting one error per value.
    """
    value = _visible(value).strip()
    if not 1 <= len(value) <= 100:
        raise ValueError("column name must be 1-100 characters")
    return value


# The same rules as a pydantic type, for the documented request schema.
ColumnName = Annotated[str, AfterValidator(check_column_name)]
