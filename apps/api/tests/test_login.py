import base64
from typing import cast

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from benchpress_api.auth import CSRF_HEADER
from benchpress_api.main import create_app
from benchpress_api.models import LoginAttempt, User, UserSession
from benchpress_api.security.passwords import PasswordHasher
from benchpress_api.settings import Settings

from world import PASSWORD, World, login, set_password_hash

pytestmark = pytest.mark.anyio

Sessions = async_sessionmaker[AsyncSession]


async def test_login_sets_a_strict_cookie_and_returns_the_session(
    alice: World, client: AsyncClient, settings: Settings
) -> None:
    response = await login(client, "  Alice@Example.COM ")

    assert response.status_code == 200
    body = response.json()
    assert body["user"] == {"id": str(alice.alice), "email": "alice@example.com"}
    assert body["organizations"] == [{"id": str(alice.org_a), "name": "A", "role": "owner"}]
    assert body["csrf_token"]

    cookie = response.headers["set-cookie"].lower()
    assert cookie.startswith(f"{settings.session_cookie_name}=")
    for attribute in ("httponly", "samesite=strict", "path=/", "max-age=604800"):
        assert attribute in cookie
    assert "domain=" not in cookie


async def test_session_endpoint_needs_a_cookie_and_issues_new_valid_tokens(
    alice: World, client: AsyncClient
) -> None:
    assert (await client.get("/api/auth/session")).status_code == 401

    login_token = (await login(client, "alice@example.com")).json()["csrf_token"]
    again = await client.get("/api/auth/session")

    assert again.status_code == 200
    assert again.json()["user"]["id"] == str(alice.alice)
    assert again.json()["csrf_token"] != login_token
    # A token from an earlier call (e.g. before a page reload) still works.
    logout = await client.post("/api/auth/logout", headers={CSRF_HEADER: login_token})
    assert logout.status_code == 204


async def test_every_login_creates_a_new_session(
    alice: World, client: AsyncClient, app_sessions: Sessions, settings: Settings
) -> None:
    await login(client, "alice@example.com")
    first = client.cookies.get(settings.session_cookie_name)
    await login(client, "alice@example.com")
    second = client.cookies.get(settings.session_cookie_name)

    assert first and second and first != second
    async with app_sessions() as s:
        assert await s.scalar(select(func.count()).select_from(UserSession)) == 2


async def test_failures_are_indistinguishable_and_always_hash(
    alice: World, client: AsyncClient, verify_calls: list[str]
) -> None:
    wrong_password = await login(client, "alice@example.com", "not the password at all")
    unknown_user = await login(client, "nobody@example.com")

    assert wrong_password.status_code == unknown_user.status_code == 401
    assert (
        wrong_password.json() == unknown_user.json() == {"error": {"code": "invalid_credentials"}}
    )
    assert "set-cookie" not in wrong_password.headers
    # One verification each: the real hash, then the startup dummy hash.
    assert len(verify_calls) == 2
    assert verify_calls[0] != verify_calls[1]


async def test_full_hashing_queue_answers_503_with_retry_after(
    alice: World, settings: Settings, app_sessions: Sessions
) -> None:
    app = create_app(settings.model_copy(update={"hash_concurrency": 1, "hash_queue_limit": 0}))
    async with app.router.lifespan_context(app):
        hasher = cast(PasswordHasher, app.state.password_hasher)
        async with (
            AsyncClient(
                transport=ASGITransport(app=app),
                base_url="http://test",
                headers={"Sec-Fetch-Site": "same-origin"},
            ) as client,
            hasher.slot(),  # the only slot is busy
        ):
            response = await login(client, "alice@example.com")

    assert response.status_code == 503
    assert response.json() == {"error": {"code": "hashing_busy"}}
    assert int(response.headers["Retry-After"]) >= 1
    # The password was never checked, so the attempt is not counted as a failure.
    async with app_sessions() as s:
        assert await s.scalar(select(func.count()).select_from(LoginAttempt)) == 0


async def test_rejected_before_hashing(
    alice: World, client: AsyncClient, bare_client: AsyncClient, verify_calls: list[str]
) -> None:
    cross_site = await bare_client.post(
        "/api/auth/login", json={"email": "alice@example.com", "password": PASSWORD}
    )
    too_long = await login(client, "alice@example.com", "x" * 129)

    assert cross_site.status_code == 403  # login CSRF
    assert too_long.status_code == 422
    assert verify_calls == []


async def test_outdated_hash_is_upgraded_on_login(
    world: World, client: AsyncClient, app_sessions: Sessions
) -> None:
    weak = PasswordHasher(Settings(environment="dev", argon2_time_cost=1, argon2_memory_cost=8192))
    await set_password_hash(app_sessions, world.alice, await weak.hash(PASSWORD))

    assert (await login(client, "alice@example.com")).status_code == 200

    async with app_sessions() as s:
        stored = await s.scalar(select(User.password_hash).where(User.id == world.alice))
    assert stored is not None and stored.startswith("$argon2id$v=19$m=65536,t=3,p=4$")


async def test_logout_needs_csrf_and_deletes_the_session_on_the_server(
    alice: World, client: AsyncClient, app_sessions: Sessions, settings: Settings
) -> None:
    token = (await login(client, "alice@example.com")).json()["csrf_token"]
    cookie = client.cookies.get(settings.session_cookie_name)

    assert (await client.post("/api/auth/logout")).status_code == 403
    response = await client.post("/api/auth/logout", headers={CSRF_HEADER: token})

    assert response.status_code == 204
    assert "max-age=0" in response.headers["set-cookie"].lower()
    async with app_sessions() as s:
        assert await s.scalar(select(func.count()).select_from(UserSession)) == 0
    # Replaying the old cookie does not bring the session back.
    assert cookie is not None
    client.cookies.set(settings.session_cookie_name, cookie)
    assert (await client.get("/api/auth/session")).status_code == 401


async def test_prod_cookie_uses_the_host_prefix_and_secure(
    alice: World, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BENCHPRESS_KEK_CURRENT_VERSION", "1")
    monkeypatch.setenv("BENCHPRESS_KEK_1", base64.b64encode(b"p" * 32).decode())
    prod = settings.model_copy(update={"environment": "prod", "csrf_secret": SecretStr("p" * 32)})
    app = create_app(prod)
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(
            transport=transport, base_url="https://test", headers={"Sec-Fetch-Site": "same-origin"}
        ) as client:
            response = await login(client, "alice@example.com")

    assert response.status_code == 200
    cookie = response.headers["set-cookie"].lower()
    assert cookie.startswith("__host-session=")
    assert "secure" in cookie and "domain=" not in cookie and "path=/" in cookie
