"""Prompt templates (ADR-0008 section 2): `{{column}}`, one pass, nothing else."""

import pytest

from benchpress_api.services.prompt_template import render, value_text, variables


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
