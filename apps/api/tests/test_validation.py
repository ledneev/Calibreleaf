"""Names, descriptions and column names (validation.py; security reviews of PR #12, L2/L-A/L-B)."""

import unicodedata

import pytest
from pydantic import TypeAdapter, ValidationError

from benchpress_api.security import unicode_tables
from benchpress_api.validation import Description, DisplayName, check_column_name

NAME = TypeAdapter[str](DisplayName)
DESCRIPTION = TypeAdapter[str](Description)

# Found by the second review: blank or default-ignorable, yet accepted after the L2 fix.
IGNORABLE = ["\u115f", "\u1160", "\uffa0", "\u034f", "\u17b4", "\ufe0f", "\u3164"]
# Known limitation (ADR-0005): refused as well, although some scripts and emoji use them.
JOINERS = ["\u200c", "\u200d"]


def _refused_as_name(value: str) -> bool:
    try:
        NAME.validate_python(value)
    except ValidationError:
        return True
    return False


def _refused_as_column(value: str) -> bool:
    try:
        check_column_name(value)
    except ValueError:
        return True
    return False


@pytest.mark.parametrize("char", IGNORABLE + JOINERS)
def test_default_ignorable_characters_are_refused(char: str) -> None:
    assert _refused_as_name(char)
    assert _refused_as_name(f"Alpha{char}Beta")
    assert _refused_as_column(char)
    assert _refused_as_column(f"col{char}")


@pytest.mark.parametrize("value", ["\u0301", "\u0301\u0302", "\u20dd"])
def test_a_name_needs_a_character_that_is_not_a_combining_mark(value: str) -> None:
    assert _refused_as_name(value)
    assert _refused_as_column(value)


@pytest.mark.parametrize("value", ["Alpha", "Café", "Проект", "e\u0301"])
def test_ordinary_names_pass(value: str) -> None:
    assert NAME.validate_python(value) == unicodedata.normalize("NFC", value)
    assert check_column_name(value) == unicodedata.normalize("NFC", value)


def test_table_matches_the_unicode_version_of_this_python() -> None:
    # A Python upgrade changes unicodedata; regenerate the table from the same version.
    assert unicodedata.unidata_version == unicode_tables.UNICODE_VERSION
    assert unicode_tables.is_default_ignorable("\u00ad")
    assert not unicode_tables.is_default_ignorable("a")
