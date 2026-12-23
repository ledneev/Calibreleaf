"""Prompt templates (ADR-0008 section 2): `{{column}}`, one pass, nothing else."""

import pytest

from benchpress_api.services.prompt_template import (
    has_literal_open_braces,
    render,
    value_text,
    variables,
)


def test_variables_are_unique_and_in_first_seen_order() -> None:
    assert variables("{{b}} {{a}} {{b}} {{_c9}}") == ["b", "a", "_c9"]


@pytest.mark.parametrize(
    "template",
    [
        "{{ q }}",  # spaces inside the braces
        "{{9q}}",  # starts with a digit
        "{{q-1}}",  # not a name character
        "{{a.b}}",  # no expressions
        "{q}",
        "{{" + "a" * 65 + "}}",  # longer than 64
    ],
)
def test_anything_else_between_braces_is_text(template: str) -> None:
    assert variables(template) == []
    assert render(template, {"q": "x", "9q": "x", "a": "x"}) == template


def test_a_name_of_64_characters_is_a_variable() -> None:
    name = "a" * 64
    assert variables("{{" + name + "}}") == [name]


def test_rendering_is_one_pass() -> None:
    """A value holding `{{x}}` is inserted as is and never expanded again."""
    assert render("{{q}} / {{x}}", {"q": "{{x}}", "x": "X"}) == "{{x}} / X"


@pytest.mark.parametrize(
    ("value", "text"),
    [("text", "text"), (3, "3"), (2.5, "2.5"), (True, "true"), (False, "false"), (None, "")],
)
def test_values_as_text(value: str | int | float | bool | None, text: str) -> None:
    assert value_text(value) == text


def test_a_missing_column_renders_as_nothing() -> None:
    assert render("[{{q}}]", {}) == "[]"


def test_estimate_reads_each_value_once_for_repeated_utf8_placeholders(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from benchpress_api.services import prompt_template

    template = "{{q}}" * 12000 + "{{missing}}{{n}}{{ spaced }}"
    data = {"q": "\U0001f40b{{q}}", "n": True}
    system = "\u00e9"
    expected = len((system + render(template, data)).encode())
    calls = 0

    def observe(value: str | int | float | bool | None) -> str:
        nonlocal calls
        calls += 1
        return value_text(value)

    monkeypatch.setattr(prompt_template, "value_text", observe)
    layout = prompt_template.PromptSize.compile(system, template)
    assert layout.rendered_bytes(data) == expected
    assert calls == 3


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("", False),
        ("constant", False),
        ("{{a}}{{_b9}}{{a}}", False),
        ("{{{q}}}", False),
        ("{{" + "a" * 64 + "}}", False),
        ('{"outer":{"value":true}}', False),
        ("{{q}} {{user question}}", True),
        ("{{ q }}{{q}}", True),
        ("{{a}}{{customer-id}}{{b}}", True),
        ("{{вопрос}}", True),
        ("{{9q}}", True),
        ("{{" + "a" * 65 + "}}", True),
        ("{{unfinished", True),
        ("{{{{q}}}}", True),
    ],
)
def test_literal_open_braces_only_in_original_spans(source: str, expected: bool) -> None:
    assert has_literal_open_braces(source) is expected
