"""Our own minimal prompt templates (ADR-0008 section 2): `{{column}}`, nothing else.

A variable is `{{name}}` with a name matching `[A-Za-z_][A-Za-z0-9_]{0,63}`, written
without spaces; anything else between braces (`{{ x }}`, an expression, a longer name) is
plain text. Rendering is one pass over the template: a value that itself contains
`{{x}}` is inserted as is and never expanded again. No Jinja, no escaping, no logic.
"""

import json
import re
from collections import Counter
from collections.abc import Iterator, Mapping
from dataclasses import dataclass

from benchpress_api.services.datasets import Scalar

VARIABLE = re.compile(r"\{\{([A-Za-z_][A-Za-z0-9_]{0,63})\}\}")


def variables(template: str) -> list[str]:
    """The variable names of a template, each once, in first-seen order."""
    return list(dict.fromkeys(m[1] for m in VARIABLE.finditer(template)))


def has_literal_open_braces(template: str) -> bool:
    """Only inspect literal spans of the user template. Do not join spans across a match."""
    start = 0
    for match in VARIABLE.finditer(template):
        if template.find("{{", start, match.start()) != -1:
            return True
        start = match.end()
    return template.find("{{", start) != -1


def value_text(value: Scalar | None) -> str:
    """How a dataset value is written into a prompt: a string as is, a number or a boolean
    as JSON text, null (or a column the item does not have) as nothing."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return json.dumps(value)  # bool before int is handled by json: true / false


def render(template: str, item: Mapping[str, Scalar]) -> str:
    return VARIABLE.sub(lambda m: value_text(item.get(m[1])), template)


def render_parts(template: str, item: Mapping[str, Scalar]) -> Iterator[str]:
    """Render without allocating the concatenation of repeated large values."""
    values = {name: value_text(item.get(name)) for name in variables(template)}
    end = 0
    for match in VARIABLE.finditer(template):
        yield template[end : match.start()]
        yield values[match[1]]
        end = match.end()
    yield template[end:]


@dataclass(frozen=True)
class PromptSize:
    literal_bytes: int
    occurrences: Counter[str]

    @classmethod
    def compile(cls, system: str, template: str) -> "PromptSize":
        occurrences = Counter(match[1] for match in VARIABLE.finditer(template))
        placeholders = sum((len(name) + 4) * count for name, count in occurrences.items())
        return cls(len(system.encode()) + len(template.encode()) - placeholders, occurrences)

    def rendered_bytes(self, data: Mapping[str, Scalar]) -> int:
        return self.literal_bytes + sum(
            count * len(value_text(data.get(name)).encode())
            for name, count in self.occurrences.items()
        )
