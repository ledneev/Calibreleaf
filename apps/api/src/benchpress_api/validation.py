"""Field types for user-supplied identity data, shared by the CLI and the API.

Names and text shown to other users are normalized to NFC, so two spellings of the same
characters (composed and decomposed) are one name for uniqueness and display, and must
not contain characters that hide or fake what is shown:
- control (Cc) and format (Cf): NUL fails in Postgres, bidi overrides (U+202E) reorder text;
- line and paragraph separators (Zl, Zp): a line break inside a single-line name;
- Unicode Default_Ignorable_Code_Point (fillers such as U+3164, U+115F, U+FFA0, the
  combining grapheme joiner, variation selectors, ZWNJ/ZWJ), from a table generated from
  the Unicode data files (`security/unicode_tables.py`);
- characters that render blank although they are visible symbols (`_BLANK`: U+2800).
A name must also contain at least one character that is not a combining mark (Mn, Me).
Known limitation (ADR-0005): ZWNJ, ZWJ and U+FE0F are refused although some scripts and
emoji sequences need them. Lookalikes from other scripts (Latin A vs Cyrillic U+0410) are
out of scope.
"""

import re
import unicodedata
from typing import Annotated

from pydantic import AfterValidator, StringConstraints

from benchpress_api.repositories.users import normalize_email
from benchpress_api.security.unicode_tables import is_default_ignorable

# Cc control, Cf format, Zl/Zp separators, Co private use, Cn unassigned. Cn follows the
# Unicode version of this Python's unicodedata (15.1.0 on 3.13): characters added later
# are refused until Python is upgraded (ADR-0005).
_FORBIDDEN_CATEGORIES = frozenset({"Cc", "Cf", "Zl", "Zp", "Co", "Cn"})
# Visible-class symbols that display as nothing and are not default-ignorable (security
# review of PR #12, L2). U+3164 is default-ignorable; kept here as the reviewed example.
# Hangul filler, Braille pattern blank, musical symbol null notehead (So, blank in
# common fonts; third security review of PR #12, L2).
_BLANK = frozenset(map(chr, (0x3164, 0x2800, 0x1D159)))
_COMBINING = frozenset({"Mn", "Me"})
# At most this many combining marks in a row: real text (Hebrew with niqqud and
# cantillation, Hindi, Tamil, Thai; tests/test_validation.py) stays under it, stacked
# "zalgo" marks that spill over neighbouring lines do not. Tibetan stacks not checked.
_MAX_COMBINING_RUN = 4
# ZWNJ and ZWJ (allowed in descriptions) do not end a run: under UAX #29 the marks after
# them belong to the same grapheme (fourth security review of PR #12, L1).
_JOINERS = frozenset(map(chr, (0x200C, 0x200D)))
# Tags do not end a run either, and an unassigned (Cn) code point counts as a mark: some
# are combining marks in newer Unicode, e.g. U+0897 (fifth security review, LOW-2).
_RUN_TRANSPARENT = _JOINERS | frozenset(map(chr, range(0xE0020, 0xE0080)))
_RUN_COUNTED = _COMBINING | {"Cn"}

# Length limits, in Unicode code points and UTF-8 bytes, checked after NFC normalization
# (`_bounded`). Names and descriptions are also capped at the same number of code points
# before normalization, after surrounding whitespace is stripped (StringConstraints).
NAME_MAX_CHARS = 200
NAME_MAX_BYTES = 600
DESCRIPTION_MAX_CHARS = 2000
DESCRIPTION_MAX_BYTES = 6000
COLUMN_NAME_MAX_CHARS = 100
COLUMN_NAME_MAX_BYTES = 300


def _visible(
    value: str,
    allowed: str = "",
    forbidden: frozenset[str] = _FORBIDDEN_CATEGORIES,
    max_run: int = _MAX_COMBINING_RUN,
) -> str:
    """NFC-normalize and refuse hidden or faking characters (module docstring)."""
    value = unicodedata.normalize("NFC", value)
    for c in value:
        if c in allowed:
            continue
        if unicodedata.category(c) in forbidden or c in _BLANK or is_default_ignorable(c):
            raise ValueError("contains control, invisible or blank characters")
    run = 0
    for c in value:
        if c in _RUN_TRANSPARENT:  # marks after a joiner or tag stay on the same base
            continue
        run = run + 1 if unicodedata.category(c) in _RUN_COUNTED else 0
        if run > max_run:
            raise ValueError("too many combining marks in a row")
    return value


def _visible_name(value: str) -> str:
    value = _visible(value)
    if value and all(unicodedata.category(c) in _COMBINING for c in value):
        raise ValueError("needs at least one character that is not a combining mark")
    return value


def _display_name(value: str) -> str:
    return _bounded(_visible_name(value), max_chars=NAME_MAX_CHARS, max_bytes=NAME_MAX_BYTES)


def _bounded(value: str, max_chars: int, max_bytes: int) -> str:
    """Length limits, checked AFTER normalization: NFC can turn one code point into
    several (U+1D160 into 3), so a limit checked before it can be exceeded 3 times
    (second security review of PR #12, L-B). The byte bound limits storage whatever the
    script: three bytes per character fit (a full name in CJK), four-byte ones less."""
    if len(value) > max_chars or len(value.encode("utf-8")) > max_bytes:
        raise ValueError(f"at most {max_chars} characters and {max_bytes} bytes")
    return value


# Free text also allows what scripts and emoji need and names refuse (decision after the
# third security review of PR #12): ZWNJ and ZWJ (Persian, Indic scripts, emoji ZWJ
# sequences) and the emoji variation selector U+FE0F. Bidi controls (including LRM/RLM),
# other control and format characters and line/paragraph separators stay refused.
_TEXT_EXTRA = "\n\t" + "".join(map(chr, (0x200C, 0x200D, 0xFE0F, 0xFE0E)))
# Tag characters: subdivision flags (England, Scotland, Wales) are a black flag followed
# by tags (fourth security review of PR #12, L4). A text of tags alone is not visible.
_TAGS = "".join(map(chr, range(0xE0020, 0xE0080)))
_TEXT_ALLOWED = _TEXT_EXTRA + _TAGS
# ... but only inside a flag: black flag, 1-6 tag letters or digits, cancel tag. Tags
# anywhere else would carry invisible ASCII text that LLMs, search and copy-paste see
# ("ASCII smuggling"; fifth security review of PR #12, LOW-1).
_FLAG = re.compile(
    chr(0x1F3F4)
    + "["
    + chr(0xE0030)
    + "-"
    + chr(0xE0039)
    + chr(0xE0061)
    + "-"
    + chr(0xE007A)
    + "]{1,6}"
    + chr(0xE007F)
)
_TAG_SET = frozenset(_TAGS)
# Free text is not refused for unassigned (Cn) code points: emoji newer than this Python's
# Unicode version (Emoji 16 on 3.13) are typed today. Names keep refusing them.
_TEXT_FORBIDDEN = _FORBIDDEN_CATEGORIES - {"Cn"}
# Liturgical Hebrew and Quranic Arabic put 5 marks on a letter; names keep the limit of 4.
_TEXT_MAX_COMBINING_RUN = 8
# Cn is not "visible": it may be a mark of a newer Unicode version (LOW-2 above).
_INVISIBLE_CATEGORIES = frozenset({"Cc", "Cf", "Zs", "Zl", "Zp", "Mn", "Me", "Cn"})


def _is_visible(c: str) -> bool:
    return not (
        unicodedata.category(c) in _INVISIBLE_CATEGORIES or is_default_ignorable(c) or c in _BLANK
    )


def _visible_text(value: str) -> str:
    # Free text may span lines: line feeds and tabs are allowed, plus _TEXT_ALLOWED. A
    # non-empty text needs one visible character, or a string of joiners is a blank text.
    value = _visible(
        value,
        allowed=_TEXT_ALLOWED,
        forbidden=_TEXT_FORBIDDEN,
        max_run=_TEXT_MAX_COMBINING_RUN,
    )
    if value and not any(_is_visible(c) for c in value):
        raise ValueError("needs at least one visible character")
    if any(c in _TAG_SET for c in _FLAG.sub("", value)):
        raise ValueError("tag characters are allowed only inside a flag")
    return _bounded(value, max_chars=DESCRIPTION_MAX_CHARS, max_bytes=DESCRIPTION_MAX_BYTES)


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
    StringConstraints(strip_whitespace=True, min_length=1, max_length=NAME_MAX_CHARS),
    AfterValidator(_display_name),
]

# Free text shown to other users (project description). Line breaks and tabs allowed.
Description = Annotated[
    str,
    StringConstraints(strip_whitespace=True, max_length=DESCRIPTION_MAX_CHARS),
    AfterValidator(_visible_text),
]


def check_column_name(value: str) -> str:
    """Normalize a dataset column name (a key of an item) or raise ValueError.

    NFC, surrounding whitespace removed, 1 to COLUMN_NAME_MAX_CHARS characters, the rules
    of names. Returns the name to store: two keys that normalize to the same name are the
    same column. Dataset items are checked by hand, not by pydantic, so that a large
    invalid upload fails at its first problem instead of collecting one error per value.
    """
    value = _visible_name(unicodedata.normalize("NFC", value).strip())
    if not value:
        raise ValueError("column name must not be empty")
    return _bounded(value, max_chars=COLUMN_NAME_MAX_CHARS, max_bytes=COLUMN_NAME_MAX_BYTES)


# The same rules as a pydantic type, for the documented request schema.
ColumnName = Annotated[str, AfterValidator(check_column_name)]
