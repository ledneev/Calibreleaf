import uuid

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from pydantic import SecretStr, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from benchpress_api.auth import CSRF_HEADER, CsrfProtectedSession, new_csrf_token
from benchpress_api.clock import utc_now
from benchpress_api.security.csrf import issue_token, verify_token
from benchpress_api.services import sessions
from benchpress_api.settings import Settings

from world import World

pytestmark = pytest.mark.anyio

SECRET = b"s" * 32
OTHER_SECRET = b"o" * 32


# --- 1. Fetch Metadata / Origin -------------------------------------------------------


@pytest.fixture
def probe_app(app: FastAPI) -> FastAPI:
    @app.post("/_test/write")
    async def write() -> str:
        return "ok"

    @app.get("/_test/read")
    async def read() -> str:
        return "ok"

    return app


@pytest.mark.parametrize(
    ("headers", "allowed"),
    [
        ({"Sec-Fetch-Site": "same-origin"}, True),
        ({"Sec-Fetch-Site": "same-site"}, False),
        ({"Sec-Fetch-Site": "cross-site"}, False),
        ({"Sec-Fetch-Site": "none"}, False),
        # Sec-Fetch-Site wins over a matching Origin.
        ({"Sec-Fetch-Site": "cross-site", "Origin": "http://localhost:5173"}, False),
        # Fallback on Origin only when Sec-Fetch-Site is absent.
        ({"Origin": "http://localhost:5173"}, True),
        ({"Origin": "http://evil.example"}, False),
        ({"Origin": "null"}, False),
        ({}, False),
    ],
)
async def test_unsafe_methods_need_same_origin(
    probe_app: FastAPI, bare_client: AsyncClient, headers: dict[str, str], allowed: bool
) -> None:
    response = await bare_client.post("/_test/write", headers=headers)

    if allowed:
        assert response.status_code == 200
    else:
        assert response.status_code == 403
        assert response.json() == {"error": {"code": "cross_site_request"}}


async def test_safe_methods_are_not_checked(probe_app: FastAPI, bare_client: AsyncClient) -> None:
    response = await bare_client.get("/_test/read", headers={"Sec-Fetch-Site": "cross-site"})
    assert response.status_code == 200


# --- 2. Session-bound HMAC token ------------------------------------------------------


def test_token_roundtrip_and_binding_to_the_session() -> None:
    sid = uuid.uuid4()
    first, second = issue_token(SECRET, sid), issue_token(SECRET, sid)

    assert first != second  # random part: two tokens of one session differ
    assert verify_token(first, sid, [SECRET])
    assert verify_token(second, sid, [SECRET])
    assert not verify_token(first, uuid.uuid4(), [SECRET])
    assert not verify_token(first, sid, [OTHER_SECRET])
    assert str(sid) not in first and sid.hex not in first


@pytest.mark.parametrize("mangle", ["swap_random", "flip_mac", "no_dot", "garbage", "empty"])
def test_malformed_or_tampered_tokens_are_rejected(mangle: str) -> None:
    sid = uuid.uuid4()
    token = issue_token(SECRET, sid)
    random_part, mac_part = token.split(".")
    other_random = issue_token(SECRET, sid).split(".")[0]
    bad = {
        "swap_random": f"{other_random}.{mac_part}",
        "flip_mac": f"{random_part}.{mac_part[:-2]}{'AA' if mac_part[-2:] != 'AA' else 'BB'}",
        "no_dot": random_part + mac_part,
        "garbage": "%%%.@@@",
        "empty": "",
    }[mangle]

    assert not verify_token(bad, sid, [SECRET])


def test_secret_rotation() -> None:
    sid = uuid.uuid4()
    old = Settings(environment="dev", csrf_secret=SecretStr("old" * 11))
    rotating = Settings(
        environment="dev",
        csrf_secret=SecretStr("new" * 11),
        csrf_previous_secret=SecretStr("old" * 11),
    )
    rotated = Settings(environment="dev", csrf_secret=SecretStr("new" * 11))

    token_before = new_csrf_token(old, sid)
    token_during = new_csrf_token(rotating, sid)

    assert verify_token(token_before, sid, rotating.csrf_accepted_secrets)
    # Issuing uses only the current secret.
    assert verify_token(token_during, sid, rotated.csrf_accepted_secrets)
    assert not verify_token(token_before, sid, rotated.csrf_accepted_secrets)


def test_prod_rejects_the_dev_secret() -> None:
    with pytest.raises(ValidationError, match="csrf_secret"):
        Settings(environment="prod")
    with pytest.raises(ValidationError, match="csrf_secret"):
        Settings(environment="prod", csrf_secret=SecretStr("short"))
    # The previous secret, used during rotation, must meet the same rules.
    with pytest.raises(ValidationError, match="csrf_previous_secret"):
        Settings(
            environment="prod",
            csrf_secret=SecretStr("x" * 32),
            csrf_previous_secret=SecretStr("dev-only-secret-do-not-use-in-production"),
            rate_limit_key_secret=SecretStr("y" * 32),
            allowed_origin="https://bench.example",
        )


@pytest.fixture
def protected_app(app: FastAPI) -> FastAPI:
    @app.post("/_test/protected")
    async def protected(current: CsrfProtectedSession) -> str:
        return str(current.user.user_id)

    return app


async def _login(
    sessions_factory: async_sessionmaker[AsyncSession], settings: Settings, user: uuid.UUID
) -> sessions.CreatedSession:
    async with sessions_factory() as s, s.begin():
        return await sessions.create(
            s, user, now=utc_now(), settings=settings, user_agent=None, ip=None
        )


async def test_authenticated_writes_need_a_token_of_this_session(
    protected_app: FastAPI,
    client: AsyncClient,
    world: World,
    app_sessions: async_sessionmaker[AsyncSession],
    settings: Settings,
) -> None:
    mine = await _login(app_sessions, settings, world.alice)
    other = await _login(app_sessions, settings, world.bob)
    client.cookies.set(settings.session_cookie_name, mine.token)

    missing = await client.post("/_test/protected")
    foreign = await client.post(
        "/_test/protected", headers={CSRF_HEADER: new_csrf_token(settings, other.session.id)}
    )
    valid = await client.post(
        "/_test/protected", headers={CSRF_HEADER: new_csrf_token(settings, mine.session.id)}
    )

    assert missing.status_code == 403
    assert missing.json() == {"error": {"code": "csrf_invalid"}}
    assert foreign.status_code == 403
    assert valid.status_code == 200
    assert valid.json() == str(world.alice)
