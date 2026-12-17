import json
from typing import Any

import pytest

from benchpress_api.services.checks import ColumnCheck, Profile, SchemaCheck, ValidCheck
from benchpress_worker import evaluation

EXACT = ColumnCheck(kind="exact", expected_column="expected")
CONTAINS = ColumnCheck(kind="contains", expected_column="needle")
VALID = ValidCheck(kind="json_valid")


def test_exact_order_and_literal_contains() -> None:
    rules = evaluation.compile_checks((EXACT, CONTAINS), Profile())
    for expected, output in [
        (" Café\u2003Straße  ς ", "cafe\u0301\tSTRASSE\nΣ"),
        ("i\u0307", "İ"),
        ("foo bar", "foo  bar"),
    ]:
        actual = rules.evaluate({"expected": expected, "needle": expected}, output)
        assert [x.passed for x in actual] == [True, False]
    actual = rules.evaluate({"expected": "X", "needle": "[.*]"}, "a[.*]b")
    assert [x.detail_code for x in actual] == ["exact_mismatch", None]
    assert rules.evaluate({"expected": "x", "needle": "y"}, "")[0].detail_code == "empty_output"
    for count in (256, 257):
        output = "x" + "\u0300" * count
        pair = rules.evaluate({"expected": "x", "needle": "x"}, output)
        assert pair[0].detail_code == ("exact_mismatch" if count == 256 else "evaluation_limit")
        assert pair[1].passed is True


def json_rules(schema: dict[str, Any]) -> evaluation.Evaluator:
    return evaluation.compile_checks(
        (VALID, SchemaCheck(kind="json_schema", schema_text=json.dumps(schema))), Profile()
    )


@pytest.mark.parametrize(
    "text",
    [
        "",
        " ",
        "[] trailing",
        "~~~json\n{}\n~~~",
        "NaN",
        "Infinity",
        "-Infinity",
        '{"x":0,"x":1}',
        '"\\udfff"',
        "9" * 257,
        "1e-1001",
        "[" * 65 + "]" * 65,
    ],
)
def test_invalid_json(text: str) -> None:
    pair = json_rules({}).evaluate({}, text)
    assert [x.detail_code for x in pair] == ["json_invalid"] * 2


def test_one_parse_with_precedence_and_resource_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    rules = json_rules({})
    for text in (
        "true",
        "null",
        '""',
        "1e1000",
        "9" * 256,
        "[" * 64 + "]" * 64,
        " " * 65_534 + "1",
        " " * 65_535 + "1",
    ):
        assert [x.passed for x in rules.evaluate({}, text)] == [True, True]
    for text in ("1" + " " * 65_536, "[" * 65_537, '"' + "é" * 32_768 + '"'):
        assert [x.detail_code for x in rules.evaluate({}, text)] == ["json_too_large"] * 2
    calls: list[int] = []

    def too_deep(*args: object, **kwargs: object) -> None:
        calls.append(1)
        raise RecursionError

    monkeypatch.setattr(json, "loads", too_deep)
    assert [x.detail_code for x in rules.evaluate({}, "{}")] == ["json_invalid"] * 2
    assert calls == [1]


@pytest.mark.parametrize(
    ("schema", "good", "bad"),
    [
        ({"type": "integer"}, "1.0", "true"),
        ({"enum": [1]}, "1e0", "true"),
        ({"const": True}, "true", "1"),
        ({"type": "object", "required": ["a"], "properties": {"a": True}}, '{"a":1}', "{}"),
        (
            {
                "type": "object",
                "properties": {"a": {"type": "number"}},
                "additionalProperties": False,
            },
            '{"a":1}',
            '{"x":1}',
        ),
        (
            {"type": "array", "items": {"type": "integer"}, "minItems": 1, "maxItems": 1},
            "[2]",
            "[3,4]",
        ),
        ({"minLength": 1, "maxLength": 1}, '"é"', '""'),
        ({"minimum": 0.1, "maximum": 0.1}, "0.10", "0.100000000000000001"),
        ({"exclusiveMinimum": 0, "exclusiveMaximum": 1}, "0.5", "1"),
    ],
)
def test_draft(schema: dict[str, Any], good: str, bad: str) -> None:
    rules = json_rules(schema)
    assert [x.passed for x in rules.evaluate({}, good)] == [True, True]
    assert [x.detail_code for x in rules.evaluate({}, bad)] == [None, "schema_mismatch"]


def test_evaluator_defect_is_not_a_pass_and_does_not_skip_other_checks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rules = json_rules({"type": "object"})

    def bug(*args: object, **kwargs: object) -> None:
        raise RuntimeError("sensitive")

    monkeypatch.setattr(evaluation, "matches_schema", bug)
    first, second = rules.evaluate({}, "{}")
    assert first.passed is True
    assert second.passed is None and second.detail_code == "evaluator_error"
    assert "sensitive" not in repr(second)


def test_invalid_stored_schema_cannot_bypass_keyword_gate() -> None:
    rules = json_rules({"$ref": "file:///nonexistent"})
    assert [x.detail_code for x in rules.evaluate({}, "{}")] == [None, "evaluator_error"]


def test_weight_product_boundary() -> None:
    # 5 * 20000 and 11 * 9091. Object keys and annotation values count.
    at = json_rules({"title": "a", "description": "b"})
    above = json_rules(
        {"type": "array", "minItems": 0, "items": True, "title": "a", "description": "b"}
    )
    assert [x.passed for x in at.evaluate({}, json.dumps([0] * 19999))] == [True, True]
    first, second = above.evaluate({}, json.dumps([0] * 9090))
    assert first.passed and second.passed is None and second.detail_code == "evaluation_limit"
