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


# Second security review of PR #12, L-B: lengths were checked before NFC, which can
# multiply them (U+1D160 becomes 3 code points), and there was no bound in bytes.
EXPANDS = chr(0x1D160)  # MUSICAL SYMBOL EIGHTH NOTE: NFC decomposes it into 3 code points
WIDE = chr(0x1F600)  # 4 bytes in UTF-8
CJK = chr(0x4E2D)  # 3 bytes in UTF-8


def test_name_length_is_checked_after_normalization() -> None:
    assert len(unicodedata.normalize("NFC", EXPANDS * 70)) == 210
    assert _refused_as_name(EXPANDS * 70)
    assert not _refused_as_name(EXPANDS * 50)  # 150 code points, 600 bytes


def test_names_are_bounded_in_bytes_too() -> None:
    assert not _refused_as_name(CJK * 200)  # 600 bytes: a full name in CJK fits
    assert not _refused_as_name(WIDE * 150)  # 600 bytes
    assert _refused_as_name(WIDE * 151)  # 604 bytes


def test_column_names_are_bounded_in_bytes() -> None:
    assert not _refused_as_column(CJK * 100)  # 300 bytes
    assert _refused_as_column(WIDE * 76)  # 304 bytes, 76 code points


def test_description_length_is_checked_after_normalization_and_in_bytes() -> None:
    def refused(value: str) -> bool:
        try:
            DESCRIPTION.validate_python(value)
        except ValidationError:
            return True
        return False

    assert refused(EXPANDS * 700)  # 2100 code points after NFC
    assert refused(WIDE * 1501)  # 6004 bytes
    assert not refused(CJK * 2000)  # 6000 bytes


ACCENT = chr(0x0301)  # COMBINING ACUTE ACCENT


@pytest.mark.parametrize(
    "value", [" " + ACCENT, ACCENT + " ", ACCENT + chr(0x3000), chr(0x3000) + ACCENT]
)
def test_column_name_is_trimmed_before_it_is_checked(value: str) -> None:
    # Third security review of PR #12, L1: trimming after the check left a column whose
    # name is a lone floating accent.
    assert _refused_as_column(value)
    assert _refused_as_name(value)


def _text(*codes: int) -> str:
    return "".join(map(chr, codes))


# Real text with combining marks: the "at most 4 in a row" rule must let it through.
REAL_SAMPLES = {
    # Hebrew with niqqud (dagesh + sheva, shin dot + hiriq): "bereshit"
    "hebrew": _text(0x05D1, 0x05BC, 0x05B0, 0x05E8, 0x05B5, 0x05D0, 0x05E9, 0x05C1, 0x05B4)
    + _text(0x05D9, 0x05EA),
    # ... and with a cantillation mark stacked on the same letter (3 marks)
    "hebrew_cantillation": _text(0x05D1, 0x05BC, 0x05B0, 0x05E8, 0x05B5, 0x05D0)
    + _text(0x05E9, 0x05C1, 0x05B4, 0x0596, 0x05D9, 0x05EA),
    "hindi": _text(0x0915, 0x094D, 0x0937, 0x0924, 0x094D, 0x0930, 0x093F, 0x092F),
    "hindi_2": _text(0x0939, 0x093F, 0x0928, 0x094D, 0x0926, 0x0940),
    "tamil": _text(0x0BA4, 0x0BAE, 0x0BBF, 0x0BB4, 0x0BCD),
    "thai": _text(0x0E19, 0x0E49, 0x0E33, 0x0E17, 0x0E35, 0x0E48),
}


@pytest.mark.parametrize("name", sorted(REAL_SAMPLES))
def test_real_text_with_combining_marks_passes(name: str) -> None:
    value = REAL_SAMPLES[name]
    assert not _refused_as_name(value), name
    assert not _refused_as_column(value), name


@pytest.mark.parametrize(
    "value",
    [
        chr(0x1D159),  # MUSICAL SYMBOL NULL NOTEHEAD: So, renders as nothing
        chr(0xE000),  # private use (Co)
        chr(0x0378),  # unassigned (Cn) in Unicode 15.1
        "Alpha" + chr(0xF8FF),  # private use inside a name
        "x" + ACCENT * 5,  # "zalgo": 5 marks in a row ("x" has no precomposed form)
        "a" + ACCENT * 199,
    ],
)
def test_blank_private_unassigned_and_stacked_marks_are_refused(value: str) -> None:
    # Third security review of PR #12, L2.
    assert _refused_as_name(value)
    assert _refused_as_column(value)


def test_four_combining_marks_in_a_row_are_allowed() -> None:
    assert not _refused_as_name("x" + _text(0x0301, 0x0302, 0x0303, 0x0304))
