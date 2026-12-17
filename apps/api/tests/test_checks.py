"""Creation and the independent validator boundary, with no external I/O."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any
from urllib.request import urlopen

import pytest
from referencing.exceptions import Unresolvable

from benchpress_api.errors import CheckProblem
from benchpress_api.services import checks
from benchpress_api.services.checks import (
    ColumnCheck,
    Profile,
    SchemaCheck,
    ValidCheck,
    compile_schema,
    validate_expected,
)


@pytest.mark.parametrize(
    "keyword",
    [
        "$ref",
        "$defs",
        "$schema",
        "$dynamicRef",
        "$dynamicAnchor",
        "$recursiveRef",
        "$id",
        "$anchor",
        "pattern",
        "patternProperties",
        "format",
        "allOf",
        "if",
        "unevaluatedItems",
        "prefixItems",
        "x-vendor",
    ],
)
def test_keyword_gate_runs_before_library(keyword: str, monkeypatch: pytest.MonkeyPatch) -> None:
    def unexpected(*args: object, **kwargs: object) -> None:
        pytest.fail("unfiltered schema reached jsonschema")

    monkeypatch.setattr(checks, "_validator", unexpected)
    node = {keyword: "file:///nonexistent"}
    for schema in [node, {"properties": {"x": {"items": {"additionalProperties": node}}}}]:
        with pytest.raises(CheckProblem) as failure:
            compile_schema(json.dumps(schema), Profile())
        assert failure.value.code == "schema_keyword_not_allowed"


def test_references_are_refused_and_bypass_cannot_retrieve(monkeypatch: pytest.MonkeyPatch) -> None:
    hits: list[bool] = []

    class Listener(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            hits.append(True)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, format: str, *args: Any) -> None:
            pass

    with HTTPServer(("127.0.0.1", 0), Listener) as listener:
        thread = threading.Thread(target=listener.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{listener.server_port}/schema"
            with urlopen(url, timeout=2) as response:
                assert response.read() == b"{}"
            assert hits == [True]
            hits.clear()
            for uri in (url, "#", "file:///nonexistent", "https://invalid.invalid/schema"):
                raw = json.dumps({"$ref": uri}).replace("$", r"\u0024")
                with pytest.raises(CheckProblem) as failure:
                    compile_schema(raw, Profile())
                assert failure.value.code == "schema_keyword_not_allowed"
            assert not hits
            with pytest.raises(Unresolvable):
                checks._validator({"$ref": url}).is_valid({"a": 1})  # pyright: ignore[reportPrivateUsage]
            assert not hits
            attempts: list[str] = []

            def forbidden(*args: object, **kwargs: object) -> None:
                attempts.append("external IO")
                raise AssertionError

            with monkeypatch.context() as context:
                context.setattr("socket.getaddrinfo", forbidden)
                context.setattr("socket.socket.connect", forbidden)
                context.setattr("urllib.request.urlopen", forbidden)
                schema = compile_schema('{"type":"object","properties":{"a":true}}', Profile())
                assert schema.validator.is_valid({"a": False})
                with pytest.raises(Unresolvable):
                    checks._validator({"$ref": url}).is_valid(None)  # pyright: ignore[reportPrivateUsage]
                assert not attempts
        finally:
            listener.shutdown()
            thread.join(timeout=2)


@pytest.mark.parametrize(
    "raw",
    [
        "true",
        "[]",
        "null",
        "{",
        '{"type":"undefined"}',
        '{"items":[]}',
        '{"required":["x","x"]}',
        '{"type":"string","type":"number"}',
        '{"const":NaN}',
        '{"const":1e1001}',
        '{"const":"\\ud800"}',
        '{"properties":{"x":4}}',
        '{"required":{}}',
        '{"maxItems":-1}',
        '{"enum":false}',
        json.dumps({"enum": list(range(129))}),
    ],
)
def test_bad_schema(raw: str) -> None:
    with pytest.raises(CheckProblem, match="invalid_schema"):
        compile_schema(raw, Profile())


def test_empty_enum_matches_nothing() -> None:
    schema = compile_schema('{"enum":[]}', Profile())
    assert not schema.validator.is_valid(None)
    assert not schema.validator.is_valid(0)


def test_raw_schema_boundaries_and_literal_keys() -> None:
    raw = json.dumps(
        {"title": 'é [ } " ]', "properties": {"$ref": {"const": {"$id": 2}}}}, ensure_ascii=False
    )
    for n in (16_383, 16_384, 16_385):
        padded = raw + " " * (n - len(raw.encode()))
        if n <= 16_384:
            assert compile_schema(padded, Profile()).validator.is_valid({"$ref": {"$id": 2}})
        else:
            with pytest.raises(CheckProblem, match="schema_too_large"):
                compile_schema(padded, Profile())
    for depth in (9, 10, 11):
        nested = '{"const":' + "[" * (depth - 1) + "0" + "]" * (depth - 1) + "}"
        if depth <= 10:
            compile_schema(nested, Profile())
        else:
            with pytest.raises(CheckProblem, match="schema_too_large"):
                compile_schema(nested, Profile())


@pytest.mark.parametrize(
    ("item", "reason"),
    [
        ({}, "missing"),
        ({"a": None}, "null"),
        ({"a": ""}, "blank"),
        ({"a": " \t"}, "blank"),
        ({"a": 1}, "number"),
        ({"a": 0.0}, "number"),
        ({"a": False}, "boolean"),
        ({"a": "a" + "\u0301" * 257}, "combining_limit"),
    ],
)
def test_rows_require_real_nonblank_strings(item: dict[str, object], reason: str) -> None:
    c = ColumnCheck(kind="exact", expected_column=" a ")
    with pytest.raises(CheckProblem) as failed:
        validate_expected((c,), item)
    assert (failed.value.code, failed.value.reason) == ("invalid_expected_value", reason)
    for value in ("0", "False", "a" + "\u0301" * 256):
        validate_expected((c,), {"a": value})


def test_launch_checks_every_version_and_rejects_duplicate_rules() -> None:
    c = ColumnCheck(kind="contains", expected_column="a")
    checks.prepare((c, ValidCheck(kind="json_valid")), Profile(), ["a"], {"q"})
    for specs, columns, variables, code in [
        ((c, c), ["a"], set[str](), "invalid_check"),
        ((c,), ["q"], set[str](), "check_column_missing"),
        ((c,), ["a"], {"q", "a"}, "invalid_check"),
        (
            (SchemaCheck(kind="json_schema", schema_text='{"$id":"#"}'),),
            ["q"],
            {"q"},
            "schema_keyword_not_allowed",
        ),
    ]:
        with pytest.raises(CheckProblem, match=code):
            checks.prepare(specs, Profile(), columns, variables)
