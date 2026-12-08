import pytest
from pydantic import SecretStr, ValidationError

from benchpress_api.providers.base import (
    CompletionAdapter,
    CompletionRequest,
    CompletionResult,
    Usage,
)
from benchpress_api.run_settings import RunSettings
from benchpress_worker.fake import Answer, Call, Fake
from benchpress_worker.settings import WorkerSettings

pytestmark = pytest.mark.anyio


async def test_fake_renders_once_and_counts_tokens() -> None:
    answer = await Fake("dev", RunSettings())(
        Call("s", "{{q}}/{{value}}", {"q": "{{value}}", "value": False}, 64)
    )
    assert answer == Answer("echo: {{value}}/false", False, 16, 21, "stop")


async def test_fake_completion_interface_matches_existing_token_and_byte_limits() -> None:
    fake = Fake("dev", RunSettings(stored_output_max_bytes=8, max_output_tokens_cap=8))
    adapter: CompletionAdapter = fake
    original = await fake(Call("s", "{{q}}", {"q": "🎉éx"}, 8))
    result = await adapter.complete(CompletionRequest("fake", "s", "🎉éx", 8), SecretStr(""))
    assert isinstance(result, CompletionResult)
    assert result.text == original.text
    assert result.usage == Usage(original.input_tokens, original.output_tokens)
    assert result.finish_reason == original.finish_reason
    assert result.output_truncated == original.truncated


async def test_fake_applies_token_and_storage_limits() -> None:
    fake = Fake("dev", RunSettings(stored_output_max_bytes=8, max_output_tokens_cap=8))
    result = await fake(Call("", "{{q}}", {"q": "🎉éx"}, 8))
    assert result == Answer("echo: ", True, 3, 8, "length")
    with pytest.raises(ValueError, match="unavailable"):
        await fake(Call("", "{{q}}", {"q": "x"}, 9))


async def test_fake_is_disabled_in_production() -> None:
    fake = Fake("prod", RunSettings())
    assert not fake.supports("fake", "fake", 64)
    assert not Fake("dev", RunSettings()).supports("fake", "other", 64)
    with pytest.raises(ValueError, match="unavailable"):
        await fake(Call("", "hello", {}, 64))


def test_prod_rejects_the_dev_database_password(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("BENCHPRESS_WORKER_DATABASE_URL", raising=False)
    with pytest.raises(ValidationError, match="production worker database password"):
        WorkerSettings(environment="prod")


def test_an_app_connection_cannot_be_used_for_the_worker() -> None:
    with pytest.raises(ValidationError, match="URL for benchpress_worker"):
        WorkerSettings(
            environment="dev",
            worker_database_url=SecretStr("postgresql+asyncpg://benchpress_app:pw@localhost/db"),
        )
