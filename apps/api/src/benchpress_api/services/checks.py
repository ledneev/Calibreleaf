"""Versioned deterministic check inputs, admission and offline JSON parsing (ADR-0008)."""

import json
import unicodedata
from collections.abc import Mapping, Sequence, Set
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal, Never, Protocol, cast

from jsonschema import Draft202012Validator  # pyright: ignore[reportMissingTypeStubs]
from pydantic import BaseModel, Field
from referencing import Registry

from benchpress_api.errors import (
    CheckColumnMissing,
    CheckProblem,
    InvalidCheck,
    InvalidExpectedValue,
    InvalidSchema,
    SchemaKeywordNotAllowed,
    SchemaTooLarge,
)
from benchpress_api.run_settings import RunSettings
from benchpress_api.validation import ColumnName

MAX_CHECKS = 4
BODY_BYTES = 65_536
ANSWER_DEPTH = 64
NUMBER_CHARS = 256
ABS_EXPONENT = 1_000
ENUM_VALUES = 128
WEIGHT_PRODUCT = 100_000
COMBINING_RUN = 256

KEYWORDS = frozenset(
    {
        "type",
        "properties",
        "required",
        "items",
        "enum",
        "const",
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "minItems",
        "maxItems",
        "minLength",
        "maxLength",
        "additionalProperties",
        "title",
        "description",
    }
)


Detail = Literal[
    "exact_mismatch",
    "not_contained",
    "empty_output",
    "json_invalid",
    "json_too_large",
    "schema_mismatch",
    "evaluation_limit",
    "evaluator_error",
]


class ColumnCheck(BaseModel, extra="forbid", frozen=True):
    kind: Literal["exact", "contains"]
    expected_column: ColumnName = Field(repr=False)


class ValidCheck(BaseModel, extra="forbid", frozen=True):
    kind: Literal["json_valid"]


class SchemaCheck(BaseModel, extra="forbid", frozen=True):
    kind: Literal["json_schema"]
    schema_text: str = Field(repr=False)


Check = ColumnCheck | ValidCheck | SchemaCheck
type Specs = tuple[Check, ...]


class Profile(
    BaseModel, extra="forbid", frozen=True, json_schema_serialization_defaults_required=True
):
    """Persist the three adjustable limits. Other v1 constants are versioned above."""

    version: Literal[1] = 1
    json_check_max_bytes: int = Field(default=65_536, ge=1, le=65_536)
    schema_max_bytes: int = Field(default=16_384, ge=1, le=16_384)
    schema_max_depth: int = Field(default=10, ge=1, le=10)

    @classmethod
    def from_settings(cls, settings: RunSettings) -> "Profile":
        return cls(
            json_check_max_bytes=settings.json_check_max_bytes,
            schema_max_bytes=settings.schema_max_bytes,
            schema_max_depth=settings.schema_max_depth,
        )


class Validator(Protocol):
    def is_valid(self, instance: object) -> bool: ...


@dataclass(frozen=True, repr=False)
class CompiledSchema:
    validator: Validator
    weight: int


def _validator(schema: object) -> Validator:
    # Keep the untyped dependency behind this interface. Never use its remote registry,
    # even when checking the shape of the user's schema against the bundled metaschema.
    draft: Any = Draft202012Validator
    registry: Registry[object] = Registry()
    return cast(Validator, draft(schema, registry=registry, format_checker=None))


def _depth(raw: str, limit: int) -> None:
    quoted = escaped = False
    depth = 0
    for ch in raw:
        if quoted:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                quoted = False
        elif ch == '"':
            quoted = True
        elif ch in "[{":
            depth += 1
            if depth > limit:
                raise SchemaTooLarge()
        elif ch in "]}":
            depth -= 1
            if depth < 0:
                raise ValueError


def _number(token: str) -> int | Decimal:
    if len(token) > NUMBER_CHARS:
        raise ValueError
    mantissa, _, exponent = token.lower().partition("e")
    if exponent and abs(int(exponent)) > ABS_EXPONENT:
        raise ValueError
    if not exponent and "." not in mantissa:
        return int(token)
    value = Decimal(token)
    return int(value) if value == value.to_integral_value() else value


def _invalid_constant(_: str) -> Never:
    raise ValueError


def _object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def _weight(value: object) -> int:
    if isinstance(value, dict):
        obj = cast(dict[str, object], value)
        size = 1
        for key, child in obj.items():
            key.encode()
            size += 1 + _weight(child)
        return size
    if isinstance(value, list):
        return 1 + sum(_weight(v) for v in cast(list[object], value))
    if isinstance(value, str):
        value.encode()  # Reject lone surrogates, including escaped ones.
    return 1


def parse_json(raw: str, depth: int) -> tuple[object, int]:
    _depth(raw, depth)
    data: object = json.loads(
        raw,
        object_pairs_hook=_object,
        parse_int=_number,
        parse_float=_number,
        parse_constant=_invalid_constant,
    )
    return data, _weight(data)


def _allow(schema: object) -> None:
    if isinstance(schema, bool):
        return
    if not isinstance(schema, dict):
        raise ValueError
    node = cast(dict[str, object], schema)
    if not KEYWORDS.issuperset(node):
        raise SchemaKeywordNotAllowed()
    # Property names and literal values in const / enum are data, never subschemas.
    if "properties" in node:
        properties = node["properties"]
        if not isinstance(properties, dict):
            raise ValueError
        for sub in cast(dict[str, object], properties).values():
            _allow(sub)
    for name in ("items", "additionalProperties"):
        if name in node:
            _allow(node[name])
    choices = node.get("enum")
    if isinstance(choices, list) and len(cast(list[object], choices)) > ENUM_VALUES:
        raise ValueError


def compile_schema(raw: str, profile: Profile) -> CompiledSchema:
    try:
        if len(raw.encode()) > profile.schema_max_bytes:
            raise SchemaTooLarge()
        schema, weight = parse_json(raw, profile.schema_max_depth)
        if not isinstance(schema, dict):
            raise ValueError
        schema = cast(dict[str, object], schema)
        _allow(schema)
        draft: Any = Draft202012Validator
        if not _validator(draft.META_SCHEMA).is_valid(schema):
            raise ValueError
        return CompiledSchema(_validator(schema), weight)
    except CheckProblem:
        raise
    except (ValueError, RecursionError):
        raise InvalidSchema() from None


def combining_limit(text: str) -> bool:
    if text.isascii():
        return False
    run = 0
    for char in text:
        run = run + 1 if unicodedata.combining(char) else 0
        if run > COMBINING_RUN:
            return True
    return False


def prepare(specs: Specs, profile: Profile, columns: Sequence[str], variables: Set[str]) -> None:
    if len(specs) > MAX_CHECKS or len(specs) != len(set(specs)):
        raise InvalidCheck("duplicate_or_limit")
    for spec in specs:
        if isinstance(spec, ColumnCheck):
            if spec.expected_column not in columns:
                raise CheckColumnMissing()
            if spec.expected_column in variables:
                raise InvalidCheck("prompt_variable")
        elif isinstance(spec, SchemaCheck):
            compile_schema(spec.schema_text, profile)


def validate_expected(specs: Specs, row: Mapping[str, object]) -> None:
    for spec in specs:
        if not isinstance(spec, ColumnCheck):
            continue
        name = spec.expected_column
        value = row.get(name)
        if name not in row:
            reason = "missing"
        elif value is None:
            reason = "null"
        elif isinstance(value, bool):
            reason = "boolean"
        elif not isinstance(value, str):
            reason = "number"
        elif not value or value.isspace():
            reason = "blank"
        elif spec.kind == "exact" and combining_limit(value):
            reason = "combining_limit"
        else:
            continue
        raise InvalidExpectedValue(reason)
