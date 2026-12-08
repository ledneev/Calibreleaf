import base64
import json
import logging
from collections.abc import AsyncIterator
from dataclasses import asdict
from typing import cast

import anyio
import anyio.lowlevel
import httpx2
import pytest
from anyio.abc import SocketAttribute, SocketStream
from pydantic import SecretStr

from benchpress_api.providers.base import (
    CompletionRequest,
    CompletionResult,
    ProviderFailure,
    Usage,
)
from benchpress_api.providers.groq import GROQ, open_groq
from benchpress_api.run_settings import RunSettings

pytestmark = pytest.mark.anyio
KEY = "synthetic-key-reflection-canary"
REQUEST = CompletionRequest("demo-model", "System", "Question", 12)


def response_data(
    *, content: str | None = "Answer", reason: str = "stop", request_id: str = "req_mock"
) -> dict[str, object]:
    return {
        "choices": [{"message": {"content": content, "reasoning": KEY}, "finish_reason": reason}],
        "usage": {
            "prompt_tokens": 8,
            "completion_tokens": 4,
            "prompt_tokens_details": {"cached_tokens": 2},
            "completion_tokens_details": {"reasoning_tokens": 3},
            "total_time": 0.25,
        },
        "x_groq": {"id": request_id},
    }


class Transport(httpx2.MockTransport):
    closed = False

    async def aclose(self) -> None:
        await anyio.lowlevel.checkpoint()
        self.closed = True
        await super().aclose()


async def test_completion_shape_usage_and_client_lifecycle() -> None:
    seen: list[httpx2.Request] = []

    def respond(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(
            200,
            json=response_data(content=None, reason="length"),
            headers={"Set-Cookie": "groq=token; Secure; Path=/"},
        )

    transport = Transport(respond)
    async with open_groq(RunSettings(), transport=transport) as adapter:
        result = await adapter.complete(REQUEST, SecretStr(KEY))
        await adapter.complete(REQUEST, SecretStr("different-org-key"))
        assert not transport.closed
    assert transport.closed
    assert isinstance(result, CompletionResult)
    assert result.usage == Usage(8, 4, 2, 3)
    assert result.request_id == "req_mock"
    assert result.output_empty_truncated
    assert result.latency_ms >= 0
    assert result.timings.total_seconds == 0.25
    assert len(seen) == 2
    assert [r.headers["Authorization"] for r in seen] == [
        f"Bearer {KEY}",
        "Bearer different-org-key",
    ]
    for request in seen:
        assert request.method == "POST"
        assert request.url == f"{GROQ.base_url}chat/completions"
        assert "Cookie" not in request.headers
        assert request.extensions["timeout"] == {
            "connect": 5.0,
            "read": 60.0,
            "write": 10.0,
            "pool": 5.0,
        }
        assert json.loads(request.content) == {
            "model": REQUEST.model,
            "messages": [
                {"role": "system", "content": "System"},
                {"role": "user", "content": "Question"},
            ],
            "max_completion_tokens": 12,
            "temperature": 0,
            "stream": False,
        }


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (302, "unexpected_redirect"),
        (401, "provider_key_rejected"),
        (403, "provider_key_rejected"),
        (404, "model_unavailable"),
        (400, "model_unavailable"),
        (413, "request_refused_by_provider"),
        (429, "rate_limited"),
        (498, "provider_capacity"),
        (503, "provider_unavailable"),
        (418, "request_rejected"),
    ],
)
async def test_statuses_do_not_retry_or_expose_raw_provider_data(status: int, code: str) -> None:
    calls = 0

    def respond(_: httpx2.Request) -> httpx2.Response:
        nonlocal calls
        calls += 1
        return httpx2.Response(
            status,
            json={"error": {"code": "model_not_found", "message": KEY}},
            headers={
                "Location": "https://redirect.invalid",
                "Retry-After": "12",
                "x-ratelimit-remaining-requests": "0",
                "x-ratelimit-reset-requests": "2h3m",
                "x-ratelimit-reset-tokens": KEY,
            },
        )

    async with open_groq(RunSettings(), transport=httpx2.MockTransport(respond)) as adapter:
        result = await adapter.complete(REQUEST, SecretStr(KEY))
    assert calls == 1
    assert isinstance(result, ProviderFailure)
    assert (result.status, result.code) == (status, code)
    assert KEY not in repr(result)
    if status == 429:
        assert result.rate_limits.retry_after_seconds == 12
        assert result.rate_limits.remaining_requests == 0
        assert result.rate_limits.reset_requests == "2h3m"
        assert result.rate_limits.reset_tokens is None


@pytest.mark.parametrize("bad_count", [True, -1, 3.2, "3", 2**31])
async def test_invalid_usage_is_unknown_for_accounting(bad_count: object) -> None:
    payload = response_data()
    cast(dict[str, object], payload["usage"])["prompt_tokens"] = bad_count
    transport = httpx2.MockTransport(lambda _: httpx2.Response(200, json=payload))
    async with open_groq(RunSettings(), transport=transport) as adapter:
        outcome = await adapter.complete(REQUEST, SecretStr(KEY))
    assert outcome == ProviderFailure("provider_response_invalid", 200, request_id="req_mock")


async def test_valid_usage_survives_invalid_output_envelope() -> None:
    payload = response_data()
    payload["choices"] = []
    transport = httpx2.MockTransport(lambda _: httpx2.Response(200, json=payload))
    async with open_groq(RunSettings(), transport=transport) as adapter:
        outcome = await adapter.complete(REQUEST, SecretStr(KEY))
    assert outcome == ProviderFailure(
        "provider_response_invalid", 200, "req_mock", Usage(8, 4, 2, 3)
    )


async def test_usage_above_output_limit_rejects_answer_and_preserves_cost_input() -> None:
    transport = httpx2.MockTransport(lambda _: httpx2.Response(200, json=response_data()))
    async with open_groq(RunSettings(), transport=transport) as adapter:
        result = await adapter.complete(
            CompletionRequest("demo-model", "System", "Question", 3), SecretStr(KEY)
        )
    assert result == ProviderFailure(
        "provider_response_invalid", 200, "req_mock", Usage(8, 4, 2, 3)
    )


@pytest.mark.parametrize("encode", [False, True])
async def test_reflected_key_is_removed_from_metadata_and_output(
    encode: bool, caplog: pytest.LogCaptureFixture
) -> None:
    canary = base64.b64encode(KEY.encode()).decode() if encode else KEY
    responses = iter(
        [
            response_data(reason=canary, request_id=canary),
            response_data(content=f"Bearer {canary}"),
        ]
    )

    def respond(_: httpx2.Request) -> httpx2.Response:
        logging.getLogger("httpcore2.http11.pr4_canary").warning("%s", canary)
        return httpx2.Response(200, json=next(responses), headers={"Set-Cookie": f"a={canary}"})

    caplog.set_level(logging.DEBUG)
    async with open_groq(RunSettings(), transport=httpx2.MockTransport(respond)) as adapter:
        result = await adapter.complete(REQUEST, SecretStr(KEY))
        rejected = await adapter.complete(REQUEST, SecretStr(KEY))
    assert isinstance(result, CompletionResult)
    assert result.text == "Answer"
    assert result.request_id is None and result.finish_reason == "unknown"
    assert isinstance(rejected, ProviderFailure) and rejected.usage == Usage(8, 4, 2, 3)
    assert canary not in caplog.text
    assert all(canary not in repr(record.__dict__) for record in caplog.records)


class FailingStream(httpx2.AsyncByteStream):
    def __init__(self, request: httpx2.Request, stage: str) -> None:
        self.request, self.stage = request, stage

    async def __aiter__(self) -> AsyncIterator[bytes]:
        if self.stage == "read":
            raise httpx2.ReadError(KEY, request=self.request)
        yield json.dumps(response_data()).encode()

    async def aclose(self) -> None:
        if self.stage == "close":
            raise httpx2.CloseError(KEY, request=self.request)


@pytest.mark.parametrize(
    ("stage", "code"),
    [
        ("connect", "provider_unreachable"),
        ("read", "outcome_unknown"),
        ("close", "outcome_unknown"),
    ],
)
async def test_transport_exception_graph_cannot_escape(
    stage: str, code: str, caplog: pytest.LogCaptureFixture
) -> None:
    raised: list[Exception] = []

    def respond(request: httpx2.Request) -> httpx2.Response:
        if stage == "connect":
            exc = httpx2.ConnectError(KEY, request=request)
            raised.append(exc)
            raise exc
        return httpx2.Response(200, stream=FailingStream(request, stage))

    caplog.set_level(logging.DEBUG)
    async with open_groq(RunSettings(), transport=httpx2.MockTransport(respond)) as adapter:
        result = await adapter.complete(REQUEST, SecretStr(KEY))
    # The outcome is a data object, and the complete graph contains no exception or HTTP object.
    assert isinstance(result, ProviderFailure) and result.code == code
    assert json.loads(json.dumps(asdict(result))) == {
        "code": code,
        "status": None,
        "request_id": None,
        "usage": None,
        "rate_limits": dict.fromkeys(
            (
                "retry_after_seconds",
                "remaining_requests",
                "remaining_tokens",
                "reset_requests",
                "reset_tokens",
            )
        ),
    }
    if raised:
        assert raised[0].args[0] == KEY
    assert KEY not in caplog.text


async def test_total_deadline_and_cancelled_client_lifetime() -> None:
    stopped = anyio.Event()

    async def respond(_: httpx2.Request) -> httpx2.Response:
        try:
            await anyio.sleep_forever()
        finally:
            stopped.set()
        raise AssertionError("request should be cancelled")

    settings = RunSettings(
        http_connect_timeout_s=0.01,
        http_read_timeout_s=0.01,
        http_write_timeout_s=0.01,
        call_deadline_margin_s=0.01,
    )
    transport = Transport(respond)
    async with open_groq(settings, transport=transport) as adapter:
        assert await adapter.complete(REQUEST, SecretStr(KEY)) == ProviderFailure("outcome_unknown")
        assert stopped.is_set()
    assert transport.closed


async def test_response_bound_and_content_encoding() -> None:
    replies = iter(
        [
            httpx2.Response(200, content=b"x" * (2 * 1024 * 1024 + 1)),
            httpx2.Response(
                200,
                stream=FailingStream(httpx2.Request("POST", GROQ.base_url), "read"),
                headers={"Content-Encoding": "gzip"},
            ),
        ]
    )
    async with open_groq(
        RunSettings(), transport=httpx2.MockTransport(lambda _: next(replies))
    ) as adapter:
        for _ in range(2):
            assert await adapter.complete(REQUEST, SecretStr(KEY)) == ProviderFailure(
                "provider_response_invalid", 200
            )


async def test_external_cancellation_closes_owned_client() -> None:
    transport = Transport(lambda _: pytest.fail("No network call expected"))
    with anyio.CancelScope() as scope:
        async with open_groq(RunSettings(), transport=transport):
            scope.cancel()
            await anyio.sleep_forever()
    assert transport.closed


async def test_client_close_error_does_not_expose_exception_graph(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class BrokenClose(httpx2.MockTransport):
        async def aclose(self) -> None:
            request = httpx2.Request(
                "POST", GROQ.base_url, headers={"Authorization": f"Bearer {KEY}"}
            )
            raise httpx2.CloseError(KEY, request=request)

    transport = BrokenClose(lambda _: httpx2.Response(200, json=response_data()))
    async with open_groq(RunSettings(), transport=transport) as adapter:
        assert isinstance(await adapter.complete(REQUEST, SecretStr(KEY)), CompletionResult)
    assert "Groq HTTP client cleanup failed" in caplog.text
    assert KEY not in caplog.text
    assert all(record.exc_info is None for record in caplog.records)


async def test_inference_read_timeout_outlasts_key_check_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    result: CompletionResult | ProviderFailure | None = None

    async def serve(stream: SocketStream) -> None:
        async with stream:
            await stream.receive()
            await anyio.sleep(10.1)
            body = json.dumps(response_data()).encode()
            await stream.send(
                f"HTTP/1.1 200 OK\r\nContent-Length: {len(body)}\r\n"
                "Connection: close\r\n\r\n".encode()
                + body
            )

    async with await anyio.create_tcp_listener(local_host="127.0.0.1") as listener:
        from benchpress_api.providers import groq

        base_url = f"http://127.0.0.1:{listener.extra(SocketAttribute.local_port)}/"
        monkeypatch.setattr(groq, "GROQ", groq.ProviderSpec("groq", base_url))
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(listener.serve, serve)
            with anyio.fail_after(20):
                async with open_groq(RunSettings()) as adapter:
                    result = await adapter.complete(REQUEST, SecretStr(KEY))
            tasks.cancel_scope.cancel()
    assert isinstance(result, CompletionResult) and result.latency_ms >= 10_000
