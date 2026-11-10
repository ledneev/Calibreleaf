"""`benchpress serve` keeps uvicorn's own proxy-header handling off (ADR-0004, decision R14).

The app applies X-Forwarded-For itself (create_app, tests in test_rate_limit.py). uvicorn
would do it a second time, trusting FORWARDED_ALLOW_IPS from the environment, where '*'
makes it take the leftmost, client-controlled address.
"""

from typing import Any

import pytest
import uvicorn
from httpx import ASGITransport, AsyncClient

from benchpress_api import cli

PROXY = ("127.0.0.1", 50000)
FORGED = "198.51.100.66"


def test_serve_runs_the_app_factory_without_proxy_headers(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, Any]] = []

    def fake_run(**kwargs: Any) -> None:
        calls.append(kwargs)

    monkeypatch.setattr(uvicorn, "run", fake_run)

    assert cli.main(["serve", "--host", "0.0.0.0", "--port", "9000"]) == cli.EXIT_OK

    assert calls == [
        {
            "app": "benchpress_api.main:create_app",
            "factory": True,
            "host": "0.0.0.0",
            "port": 9000,
            "reload": False,
            "proxy_headers": False,
        }
    ]


async def client_seen_by_app(monkeypatch: pytest.MonkeyPatch, **overrides: Any) -> str:
    """Load uvicorn's app stack as `serve` configures it, around an app that reports
    the client address, and send a forged X-Forwarded-For from a local peer."""
    monkeypatch.setenv("FORWARDED_ALLOW_IPS", "*")
    seen: list[str] = []

    async def probe(scope: dict[str, Any], receive: Any, send: Any) -> None:
        seen.append(scope["client"][0])
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    options: dict[str, Any] = cli.uvicorn_options(host="127.0.0.1", port=8000, reload=False)
    options.update(app=lambda: probe, log_config=None, **overrides)
    config = uvicorn.Config(**options)
    config.load()
    # set by load(); its declared type is partly unknown to pyright
    loaded: Any = vars(config)["loaded_app"]
    transport = ASGITransport(app=loaded, client=PROXY)
    async with AsyncClient(transport=transport, base_url="http://test") as http:
        await http.get("/", headers={"X-Forwarded-For": FORGED})
    return seen[0]


@pytest.mark.anyio
async def test_forged_forwarded_for_is_not_applied_by_uvicorn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert await client_seen_by_app(monkeypatch) == PROXY[0]


@pytest.mark.anyio
async def test_control_uvicorn_default_would_apply_the_forged_address(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Proves the test above can fail: uvicorn's default trusts '*' and takes the forgery.
    assert await client_seen_by_app(monkeypatch, proxy_headers=True) == FORGED
