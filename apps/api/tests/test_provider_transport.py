import logging
from time import monotonic

import anyio
import httpx2
import pytest
from anyio.abc import SocketAttribute, SocketStream
from pydantic import SecretStr

from benchpress_api.providers.groq import GROQ, GroqKeyChecker, KeyCheck, provider_client

pytestmark = pytest.mark.anyio
CANARY = "api-provider-transport-canary"


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (200, KeyCheck("valid")),
        (401, KeyCheck("rejected")),
        (403, KeyCheck("rejected")),
        (429, KeyCheck("unverified", "rate_limited")),
        (498, KeyCheck("unverified", "provider_unavailable")),
        (503, KeyCheck("unverified", "provider_unavailable")),
        (302, KeyCheck("unexpected_redirect")),
        (418, KeyCheck("failed")),
    ],
)
async def test_key_check_uses_fixed_url_and_never_retries(status: int, expected: KeyCheck) -> None:
    seen: list[httpx2.Request] = []

    def respond(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(
            status, content=CANARY, headers={"Location": "https://other.invalid"}
        )

    async with provider_client(httpx2.MockTransport(respond)) as client:
        assert await GroqKeyChecker(client).check_key(SecretStr(CANARY)) == expected
        assert "Authorization" not in client.headers
    (request,) = seen
    assert request.method == "GET"
    assert str(request.url) == f"{GROQ.base_url}models"
    assert request.headers["Authorization"] == f"Bearer {CANARY}"
    assert request.extensions["timeout"] == {"connect": 3.0, "read": 5.0, "write": 5.0, "pool": 0.1}


async def test_no_cookie_or_upstream_diagnostics_carry_between_checks(
    caplog: pytest.LogCaptureFixture,
) -> None:
    seen: list[httpx2.Request] = []

    def respond(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        if len(seen) == 1:
            logging.getLogger("httpcore2.http11").warning("%s", CANARY)
            return httpx2.Response(
                200,
                headers={"Set-Cookie": f"a={CANARY}; Secure; Path=/"},
                extensions={"reason_phrase": CANARY.encode()},
            )
        raise httpx2.ReadError(CANARY, request=request)

    async with provider_client(httpx2.MockTransport(respond)) as client:
        caplog.set_level(logging.DEBUG, logger="httpx2")
        checker = GroqKeyChecker(client)
        assert await checker.check_key(SecretStr(CANARY)) == KeyCheck("valid")
        assert len(client.cookies.jar) == 0
        client.cookies.set("injected", "must-not-send", domain="api.groq.com")
        assert await checker.check_key(SecretStr("second-org-test-key")) == KeyCheck(
            "unverified", "provider_network_error"
        )
    assert [r.headers.get("Cookie") for r in seen] == [None, None]
    assert [r.headers["Authorization"] for r in seen] == [
        f"Bearer {CANARY}",
        "Bearer second-org-test-key",
    ]
    assert CANARY not in caplog.text
    assert all(CANARY not in repr(r.__dict__) for r in caplog.records)


async def test_a_local_pool_timeout_is_distinct_from_a_network_timeout() -> None:
    def unavailable(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.PoolTimeout("local saturation", request=request)

    async with provider_client(httpx2.MockTransport(unavailable)) as client:
        assert await GroqKeyChecker(client).check_key(SecretStr(CANARY)) == KeyCheck("busy")


async def test_total_deadline_cancels_a_stalled_transport() -> None:
    calls = 0

    async def stalled(_: httpx2.Request) -> httpx2.Response:
        nonlocal calls
        calls += 1
        await anyio.sleep_forever()
        raise AssertionError("The deadline should cancel the request")

    async with provider_client(httpx2.MockTransport(stalled)) as client:
        started = monotonic()
        with anyio.fail_after(7):
            result = await GroqKeyChecker(client).check_key(SecretStr(CANARY))
        elapsed = monotonic() - started
    assert result == KeyCheck("unverified", "provider_timeout")
    assert calls == 1
    assert 4.8 <= elapsed < 6.5


async def test_default_transport_ignores_environment_proxy_and_does_not_follow_redirects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    counts = {"origin": 0, "proxy": 0, "redirect": 0}
    async with (
        await anyio.create_tcp_listener(local_host="127.0.0.1") as source,
        await anyio.create_tcp_listener(local_host="127.0.0.1") as proxy,
        await anyio.create_tcp_listener(local_host="127.0.0.1") as redirect,
    ):
        source_url = f"http://127.0.0.1:{source.extra(SocketAttribute.local_port)}"
        proxy_url = f"http://127.0.0.1:{proxy.extra(SocketAttribute.local_port)}"
        redirect_url = f"http://127.0.0.1:{redirect.extra(SocketAttribute.local_port)}"

        async def serve_origin(stream: SocketStream) -> None:
            async with stream:
                await stream.receive()
                counts["origin"] += 1
                await stream.send(
                    f"HTTP/1.1 302 Found\r\nLocation: {redirect_url}\r\n"
                    "Content-Length: 0\r\nConnection: close\r\n\r\n".encode()
                )

        async def serve_proxy(stream: SocketStream) -> None:
            async with stream:
                await stream.receive()
                counts["proxy"] += 1
                await stream.send(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n")

        async def serve_redirect(stream: SocketStream) -> None:
            async with stream:
                await stream.receive()
                counts["redirect"] += 1
                await stream.send(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n")

        monkeypatch.setenv("HTTP_PROXY", proxy_url)
        monkeypatch.setenv("NO_PROXY", "")
        async with anyio.create_task_group() as group:
            group.start_soon(source.serve, serve_origin)
            group.start_soon(proxy.serve, serve_proxy)
            group.start_soon(redirect.serve, serve_redirect)
            with anyio.fail_after(7):
                async with httpx2.AsyncClient(trust_env=True) as control:
                    assert (await control.get(source_url)).status_code == 200
                async with provider_client() as client:
                    assert not client.trust_env
                    assert (await client.get(source_url)).status_code == 302
            assert counts == {"origin": 1, "proxy": 1, "redirect": 0}
            group.cancel_scope.cancel()
