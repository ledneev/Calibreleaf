import asyncio
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from itertools import chain
from time import monotonic
from typing import Literal

from pydantic import SecretStr

from benchpress_api.providers.base import (
    CompletionRequest,
    CompletionResult,
    ProviderFailure,
    Usage,
)
from benchpress_api.run_settings import RunSettings
from benchpress_api.services import models_catalog, prompt_template
from benchpress_api.services.datasets import Scalar


@dataclass(frozen=True, slots=True, repr=False)
class Call:
    system: str
    template: str
    item: Mapping[str, Scalar]
    max_output_tokens: int
    defer_storage: bool = False


@dataclass(frozen=True, slots=True, repr=False)
class Answer:
    text: str
    truncated: bool
    input_tokens: int
    output_tokens: int
    finish_reason: Literal["stop", "length"]

    def stored(self, cap: int) -> "Answer":
        raw = self.text.encode()
        if len(raw) <= cap:
            return self
        return replace(self, text=raw[:cap].decode(errors="ignore"), truncated=True)


class Fake:
    def __init__(self, environment: Literal["dev", "prod"], settings: RunSettings) -> None:
        self.environment: Literal["dev", "prod"] = environment
        self.settings = settings

    def supports(self, provider: str, model: str, max_output_tokens: int) -> bool:
        spec = models_catalog.find(self.environment, provider, model)
        if spec is None or spec != models_catalog.FAKE:
            return False
        return 0 < max_output_tokens <= models_catalog.output_limit(spec, self.settings)

    async def __call__(self, call: Call) -> Answer:
        if not self.supports("fake", "fake", call.max_output_tokens):
            raise ValueError("Fake model is unavailable for this call")
        await asyncio.sleep(self.settings.fake_delay_seconds)
        result = self._answer(
            call.system,
            prompt_template.render_parts(call.template, call.item),
            call.max_output_tokens,
        )
        return (
            result if call.defer_storage else result.stored(self.settings.stored_output_max_bytes)
        )

    async def complete(
        self, request: CompletionRequest, key: SecretStr
    ) -> CompletionResult | ProviderFailure:
        if not self.supports("fake", request.model, request.max_output_tokens):
            return ProviderFailure("model_unavailable")
        started = monotonic()
        await asyncio.sleep(self.settings.fake_delay_seconds)
        answer = self._answer(request.system, (request.user,), request.max_output_tokens)
        answer = answer.stored(self.settings.stored_output_max_bytes)
        return CompletionResult(
            answer.text,
            answer.finish_reason,
            Usage(answer.input_tokens, answer.output_tokens),
            round((monotonic() - started) * 1000),
            output_truncated=answer.truncated,
        )

    def _answer(self, system: str, user_parts: Iterable[str], max_output_tokens: int) -> Answer:

        # Fake tokens are Unicode code points. Count them even past the output limit,
        # but allocate only the prefix that can be returned.
        prefix = "echo: "
        answer_tokens = 0
        remaining = max_output_tokens
        parts: list[str] = []
        for part in chain((prefix,), user_parts):
            answer_tokens += len(part)
            if remaining and part:
                kept = part[:remaining]
                parts.append(kept)
                remaining -= len(kept)
        return Answer(
            text="".join(parts),
            truncated=False,
            input_tokens=len(system) + answer_tokens - len(prefix),
            output_tokens=max_output_tokens - remaining,
            finish_reason="length" if answer_tokens > max_output_tokens else "stop",
        )
