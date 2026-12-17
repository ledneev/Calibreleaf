"""Pure, bounded v1 evaluation. Outcomes contain no response, expected value or raw error."""

import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from benchpress_api.services.checks import (
    ANSWER_DEPTH,
    WEIGHT_PRODUCT,
    Check,
    ColumnCheck,
    CompiledSchema,
    Profile,
    SchemaCheck,
    Specs,
    ValidCheck,
    combining_limit,
    compile_schema,
    parse_json,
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


@dataclass(frozen=True)
class Verdict:
    passed: bool | None
    detail_code: Detail | None = None


PASS = Verdict(True)
ERROR = Verdict(None, "evaluator_error")
LIMIT = Verdict(None, "evaluation_limit")


def _normalize(text: str) -> str:
    return unicodedata.normalize("NFC", " ".join(text.split())).casefold()


def _text(spec: ColumnCheck, expected: Mapping[str, object], text: str) -> Verdict:
    value = expected[spec.expected_column]
    if not isinstance(value, str) or not value or value.isspace():
        return ERROR
    if not text:
        return Verdict(False, "empty_output")
    if spec.kind == "contains":
        return PASS if value in text else Verdict(False, "not_contained")
    if combining_limit(text) or combining_limit(value):
        return LIMIT
    return PASS if _normalize(text) == _normalize(value) else Verdict(False, "exact_mismatch")


def matches_schema(schema: CompiledSchema, value: object, weight: int) -> Verdict:
    if schema.weight * weight > WEIGHT_PRODUCT:
        return LIMIT
    return PASS if schema.validator.is_valid(value) else Verdict(False, "schema_mismatch")


def _json(text: str, profile: Profile) -> tuple[object, int] | Verdict:
    try:
        if len(text.encode()) > profile.json_check_max_bytes:
            return Verdict(False, "json_too_large")
        return parse_json(text, ANSWER_DEPTH)
    except (ValueError, RecursionError):
        return Verdict(False, "json_invalid")
    except Exception:
        return ERROR


@dataclass(frozen=True, repr=False)
class Evaluator:
    specs: Specs
    profile: Profile
    schemas: tuple[CompiledSchema | None, ...]

    def _one(
        self,
        spec: Check,
        schema: CompiledSchema | None,
        expected: Mapping[str, object],
        text: str,
        parsed: tuple[object, int] | Verdict,
    ) -> Verdict:
        if isinstance(spec, ColumnCheck):
            return _text(spec, expected, text)
        if isinstance(spec, SchemaCheck) and schema is None:
            return ERROR
        if isinstance(parsed, Verdict):
            return parsed
        if isinstance(spec, ValidCheck):
            return PASS
        assert schema is not None
        return matches_schema(schema, *parsed)

    def evaluate(self, expected: Mapping[str, object], text: str) -> tuple[Verdict, ...]:
        needs_json = any(not isinstance(s, ColumnCheck) for s in self.specs)
        parsed = _json(text, self.profile) if needs_json else ERROR
        results: list[Verdict] = []
        for spec, schema in zip(self.specs, self.schemas, strict=True):
            try:
                results.append(self._one(spec, schema, expected, text, parsed))
            except Exception:
                results.append(ERROR)
        return tuple(results)


def compile_checks(specs: Specs, profile: Profile) -> Evaluator:
    """Revalidate stored schemas under the launch profile, once per claim."""
    schemas: list[CompiledSchema | None] = []
    for spec in specs:
        schema = None
        if isinstance(spec, SchemaCheck):
            try:
                schema = compile_schema(spec.schema_text, profile)
            except Exception:
                # The affected check is unavailable. Never run a less restricted validator.
                schema = None
        schemas.append(schema)
    return Evaluator(specs, profile, tuple(schemas))
