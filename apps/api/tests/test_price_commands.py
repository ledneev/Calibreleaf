from io import StringIO
from pathlib import Path

import httpx2
import pytest

from benchpress_api.cli import run
from benchpress_api.providers import price_commands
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
