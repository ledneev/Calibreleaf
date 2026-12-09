import argparse
import base64
import getpass
import io
import json
import logging
from collections.abc import AsyncIterator, Callable
from io import StringIO
from pathlib import Path
from typing import Protocol

import anyio
import httpx2
import pytest

from benchpress_api.cli import run
from benchpress_api.providers import groq, price_commands
from benchpress_api.providers.groq import GROQ, MODELS_URL, open_groq
from benchpress_api.run_settings import RunSettings
from benchpress_api.services.pricing import PriceSnapshot

FIXTURE = Path(__file__).with_name("fixtures") / "prices-synthetic.json"
CANARY = "synthetic-pricing-key"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("action", "prompt", "exit_code"),
    [
        ("check", "7.5e-8", 0),
        ("check", "0.00000008", 1),
        ("pull", "0.00000008", 0),
        ("pull", CANARY, 1),
    ],
)
async def test_manual_prices_cli_with_mock_transport(
    action: str, prompt: str, exit_code: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[httpx2.Request] = []
    initial = FIXTURE.read_bytes()

    def respond(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(
            200,
            json={
                "data": [
                    {"id": CANARY, "pricing": CANARY},
                    {
                        "id": "synthetic-model",
                        "pricing": {
                            "prompt": prompt,
                            "completion": "3e-7",
                            "input_cache_read": "3.75e-8",
                            "extra": CANARY,
                        },
                    },
                ]
            },
        )

    def mocked(settings: RunSettings):
        return open_groq(settings, transport=httpx2.MockTransport(respond))

    monkeypatch.setattr(price_commands, "open_groq", mocked)
    monkeypatch.setenv("GROQ_API_KEY", CANARY)
    out, err = StringIO(), StringIO()
    assert (
        await run(["prices", action, "groq", "--snapshot", str(FIXTURE)], stdout=out, stderr=err)
        == exit_code
    )
    (request,) = seen
    assert request.method == "GET" and request.url == f"{GROQ.base_url}models"
    assert request.headers["Authorization"] == f"Bearer {CANARY}"
    assert CANARY not in out.getvalue() + err.getvalue()
    assert FIXTURE.read_bytes() == initial
    if action == "pull" and exit_code == 0:
        candidate = PriceSnapshot.model_validate_json(out.getvalue())
        assert candidate.version == 2
        assert candidate.models[0].prices.input_usd_per_token is not None
        assert str(candidate.models[0].prices.input_usd_per_token) == "8E-8"
        assert candidate.models[0].source_url == MODELS_URL
        assert (
            candidate.models[0].verified_at
            > PriceSnapshot.model_validate_json(initial).models[0].verified_at
        )
        assert "candidate only" in err.getvalue()
    if action == "check" and exit_code == 0:
        assert "version 1 matches" in out.getvalue()


@pytest.mark.anyio
async def test_empty_snapshot_fails_before_reading_key(monkeypatch: pytest.MonkeyPatch) -> None:
    def unexpected() -> None:
        pytest.fail("No credential should be read without model selection")

    monkeypatch.setattr(price_commands, "_read_key", unexpected)
    err = StringIO()
    assert await run(["prices", "check", "groq"], stderr=err) == 1
    assert "select models" in err.getvalue()


pytestmark = pytest.mark.anyio
KEY = "synthetic-price-check-canary"
MODEL = "synthetic-model"
RATES = {"prompt": "0.000000075", "completion": "0.0000003", "input_cache_read": "0.0000000375"}
SNAPSHOT = Path(__file__).parent / "fixtures" / "prices-synthetic.json"


class CheckPrice(Protocol):
    async def __call__(
        self,
        respond: Callable[[httpx2.Request], httpx2.Response],
        *,
        key: str = KEY,
        action: str = "check",
        snapshot: Path = SNAPSHOT,
    ) -> tuple[int, str, int]: ...


@pytest.fixture
def check(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> CheckPrice:
    original = groq.provider_client
    caplog.set_level(logging.DEBUG)

    async def run(
        respond: Callable[[httpx2.Request], httpx2.Response],
        *,
        key: str = KEY,
        action: str = "check",
        snapshot: Path = SNAPSHOT,
    ) -> tuple[int, str, int]:
        seen: list[httpx2.Request] = []

        def guarded(request: httpx2.Request) -> httpx2.Response:
            seen.append(request)
            assert (request.method, str(request.url)) == ("GET", groq.MODELS_URL)
            assert request.headers["authorization"] == f"Bearer {KEY}"
            assert request.headers["accept-encoding"] == "identity"
            return respond(request)

        def client(_transport: httpx2.AsyncBaseTransport | None) -> httpx2.AsyncClient:
            return original(httpx2.MockTransport(guarded))

        def prompt(_message: str) -> str:
            return key

        monkeypatch.setattr(groq, "provider_client", client)
        monkeypatch.delenv("GROQ_API_KEY", raising=False)
        monkeypatch.setattr(getpass, "getpass", prompt)
        output = io.StringIO()
        exit_code = await price_commands.prices_command(
            argparse.Namespace(snapshot=str(snapshot), prices_action=action),
            stdout=output,
            stderr=output,
        )
        message = output.getvalue().strip()
        for canary in (
            KEY,
            base64.b64encode(KEY.encode()).decode().rstrip("="),
            KEY.encode().hex(),
        ):
            assert canary not in message
            assert canary not in caplog.text
            assert all(canary not in repr(record.__dict__) for record in caplog.records)
        return exit_code, message, len(seen)

    return run


@pytest.mark.parametrize("key", ["", " \t"])
async def test_empty_input_is_rejected_without_transport(check: CheckPrice, key: str) -> None:
    assert await check(lambda _: pytest.fail("unexpected request"), key=key) == (
        1,
        "error: Groq API key is empty (empty_api_key)",
        0,
    )


@pytest.mark.parametrize(
    ("status", "entry", "message"),
    [
        (401, {"id": MODEL}, "Groq price lookup failed (provider_key_rejected, HTTP 401)"),
        (503, {"id": MODEL}, "Groq price lookup failed (provider_unavailable, HTTP 503)"),
        (200, {"id": MODEL}, "Groq price lookup failed (pricing_fields_missing, HTTP 200)"),
        (
            200,
            {"id": MODEL, "pricing": {}},
            "Groq price lookup failed (pricing_fields_missing, HTTP 200)",
        ),
        (
            200,
            {"id": MODEL, "pricing": []},
            "Groq price lookup failed (provider_response_invalid, HTTP 200)",
        ),
        (
            200,
            {"id": MODEL, "pricing": {**RATES, "prompt": 1}},
            "Groq price lookup failed (provider_response_invalid, HTTP 200)",
        ),
        (
            200,
            {"id": MODEL, "pricing": {**RATES, "prompt": KEY}},
            "Groq price lookup failed (provider_response_invalid, HTTP 200)",
        ),
        (
            200,
            {"id": MODEL, "pricing": {**RATES, "prompt": "bad-price"}},
            "Groq returned invalid prices",
        ),
        (
            200,
            {"id": MODEL, "pricing": {**RATES, "prompt": "0.0000001"}},
            "Groq prices differ from the snapshot",
        ),
        (200, {"id": KEY, "pricing": RATES}, "at least one selected model is absent from Groq"),
    ],
)
async def test_status_and_schema_messages(
    check: CheckPrice, status: int, entry: dict[str, object], message: str
) -> None:
    assert await check(
        lambda _: httpx2.Response(status, json={"data": [entry]}, headers={"X-Canary": KEY})
    ) == (1, "error: " + message, 1)


async def test_matching_pricing_and_pull_without_pricing(check: CheckPrice) -> None:
    assert await check(
        lambda _: httpx2.Response(200, json={"data": [{"id": MODEL, "pricing": RATES}]})
    ) == (0, "price snapshot version 1 matches Groq", 1)
    code, output, calls = await check(
        lambda _: httpx2.Response(200, json={"data": [{"id": MODEL}]}), action="pull"
    )
    assert (code, calls) == (0, 1)
    assert (
        json.loads(output.split("\n", 1)[1])["models"][0]["prices"]["input_usd_per_token"] is None
    )


async def test_unpriced_snapshot_does_not_pass_check(check: CheckPrice, tmp_path: Path) -> None:
    payload = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    unpriced = {
        "input_usd_per_token": None,
        "output_usd_per_token": None,
        "cached_input_usd_per_token": None,
    }
    payload["models"][0]["prices"] = unpriced
    snapshot = tmp_path / "unpriced.json"
    snapshot.write_text(json.dumps(payload), encoding="utf-8")

    def respond(_request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, json={"data": [{"id": MODEL}]})

    assert await check(respond, snapshot=snapshot) == (
        1,
        "error: Groq price lookup failed (pricing_fields_missing, HTTP 200)",
        1,
    )
    code, output, calls = await check(respond, snapshot=snapshot, action="pull")
    assert (code, calls) == (0, 1)
    assert json.loads(output)["models"][0]["prices"] == unpriced


class FailingStream(httpx2.AsyncByteStream):
    def __init__(self, fail_at: str, request: httpx2.Request, error: type[httpx2.RequestError]):
        self.fail_at = fail_at
        self.request = request
        self.error = error

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield b'{"data":[]}'
        if self.fail_at == "reading_body":
            raise self.error(KEY, request=self.request)

    async def aclose(self) -> None:
        if self.fail_at == "closing_stream":
            raise self.error(KEY, request=self.request)


@pytest.mark.parametrize("phase", ["before_headers", "reading_body", "closing_stream"])
@pytest.mark.parametrize("error", [httpx2.ReadError, httpx2.ReadTimeout])
async def test_transport_phase_status_and_safe_messages(
    check: CheckPrice, phase: str, error: type[httpx2.RequestError]
) -> None:
    def respond(request: httpx2.Request) -> httpx2.Response:
        if phase == "before_headers":
            raise error(KEY, request=request)
        return httpx2.Response(
            200, stream=FailingStream(phase, request, error), headers={"X-Canary": KEY}
        )

    reason = (
        "price_lookup_timeout" if error is httpx2.ReadTimeout else "price_lookup_transport_error"
    )
    details = f"{reason}, {phase}" + ("" if phase == "before_headers" else ", HTTP 200")
    assert await check(respond) == (1, f"error: Groq price lookup failed ({details})", 1)


async def test_overall_deadline_after_headers(
    check: CheckPrice, monkeypatch: pytest.MonkeyPatch
) -> None:
    class StalledStream(httpx2.AsyncByteStream):
        async def __aiter__(self) -> AsyncIterator[bytes]:
            yield b'{"data":'
            await anyio.sleep_forever()

    monkeypatch.setattr(groq, "CHECK_DEADLINE", 0.1)
    assert await check(lambda _: httpx2.Response(200, stream=StalledStream())) == (
        1,
        "error: Groq price lookup failed (price_lookup_timeout, reading_body, HTTP 200)",
        1,
    )
