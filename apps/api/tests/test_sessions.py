import hashlib
from datetime import timedelta

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from pydantic import SecretStr, ValidationError
from sqlalchemy import inspect, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from benchpress_api.auth import CurrentSessionDep
from benchpress_api.clock import utc_now
from benchpress_api.db import DbSession
from benchpress_api.models import UserSession
from benchpress_api.services import sessions
from benchpress_api.settings import Settings, load_settings

from world import World

pytestmark = pytest.mark.anyio

Sessions = async_sessionmaker[AsyncSession]


async def _create(db: Sessions, world: World, settings: Settings) -> sessions.CreatedSession:
    async with db() as s, s.begin():
        return await sessions.create(
            s, world.alice, now=utc_now(), settings=settings, user_agent="pytest", ip="203.0.113.7"
        )


async def _resolve(
    db: Sessions, token: str, settings: Settings, shift: timedelta = timedelta()
) -> UserSession | None:
    async with db() as s, s.begin():
        found = await sessions.resolve(s, token, now=utc_now() + shift, settings=settings)
        return found.session if found else None


async def test_only_the_token_hash_is_stored(
    world: World, app_sessions: Sessions, settings: Settings
) -> None:
    created = await _create(app_sessions, world, settings)

    async with app_sessions() as s:
        stored = (await s.scalars(select(UserSession.token_hash))).all()

    assert stored == [hashlib.sha256(created.token.encode()).digest()]
    assert len(created.token) >= 43  # 32 random bytes, base64url


async def test_resolve_finds_only_the_right_token(
    world: World, app_sessions: Sessions, settings: Settings
) -> None:
    created = await _create(app_sessions, world, settings)

    found = await _resolve(app_sessions, created.token, settings)
    assert found is not None and found.user_id == world.alice
    assert await _resolve(app_sessions, created.token + "x", settings) is None


async def test_idle_timeout(world: World, app_sessions: Sessions, settings: Settings) -> None:
    created = await _create(app_sessions, world, settings)
    idle = settings.session_idle_timeout

    assert await _resolve(app_sessions, created.token, settings, idle - timedelta(minutes=1))
    # The resolve above touched last_seen_at, so measure from the stored value again.
    async with app_sessions() as s, s.begin():
        await s.execute(update(UserSession).values(last_seen_at=utc_now() - idle))
    assert await _resolve(app_sessions, created.token, settings) is None


async def test_absolute_timeout_despite_activity(
    world: World, app_sessions: Sessions, settings: Settings
) -> None:
    created = await _create(app_sessions, world, settings)
    async with app_sessions() as s, s.begin():
        await s.execute(update(UserSession).values(expires_at=utc_now() - timedelta(seconds=1)))

    assert await _resolve(app_sessions, created.token, settings) is None


async def test_last_seen_is_written_at_most_once_per_interval(
    world: World, app_sessions: Sessions, settings: Settings
) -> None:
    created = await _create(app_sessions, world, settings)
    first_seen = created.session.last_seen_at
    interval = settings.session_touch_interval

    early = await _resolve(app_sessions, created.token, settings, interval - timedelta(seconds=5))
    assert early is not None and early.last_seen_at == first_seen

    late = await _resolve(app_sessions, created.token, settings, interval + timedelta(seconds=5))
    assert late is not None and late.last_seen_at > first_seen


async def test_revoke_only_own_live_sessions(
    world: World, app_sessions: Sessions, settings: Settings
) -> None:
    created = await _create(app_sessions, world, settings)
    sid = created.session.id

    async with app_sessions() as s, s.begin():
        assert not await sessions.revoke(s, user_id=world.bob, session_id=sid, now=utc_now())
    assert await _resolve(app_sessions, created.token, settings) is not None

    async with app_sessions() as s, s.begin():
        assert await sessions.revoke(s, user_id=world.alice, session_id=sid, now=utc_now())
        assert not await sessions.revoke(s, user_id=world.alice, session_id=sid, now=utc_now())
    assert await _resolve(app_sessions, created.token, settings) is None


async def test_revoke_all_can_keep_the_current_session(
    world: World, app_sessions: Sessions, settings: Settings
) -> None:
    current = await _create(app_sessions, world, settings)
    other = await _create(app_sessions, world, settings)

    async with app_sessions() as s, s.begin():
        await sessions.revoke_all(s, user_id=world.alice, now=utc_now(), keep=current.session.id)

    assert await _resolve(app_sessions, current.token, settings) is not None
    assert await _resolve(app_sessions, other.token, settings) is None


async def test_delete_session_removes_the_row(
    world: World, app_sessions: Sessions, settings: Settings
) -> None:
    created = await _create(app_sessions, world, settings)
    async with app_sessions() as s, s.begin():
        await sessions.delete_session(s, created.session.id)
    async with app_sessions() as s:
        assert (await s.scalars(select(UserSession.id))).all() == []


@pytest.fixture
def whoami_app(app: FastAPI) -> FastAPI:
    @app.get("/_test/whoami")
    async def whoami(current: CurrentSessionDep, db: DbSession) -> str | None:
        # What the RLS policies will see in this request's transaction.
        return await db.scalar(text("select current_setting('app.user_id', true)"))

    return app


async def test_dependency_requires_a_live_session_and_sets_user_context(
    whoami_app: FastAPI,
    client: AsyncClient,
    world: World,
    app_sessions: Sessions,
    settings: Settings,
) -> None:
    missing = await client.get("/_test/whoami")
    assert missing.status_code == 401
    assert missing.json() == {"error": {"code": "not_authenticated"}}

    created = await _create(app_sessions, world, settings)
    client.cookies.set(settings.session_cookie_name, created.token)
    ok = await client.get("/_test/whoami")
    assert ok.status_code == 200
    assert ok.json() == str(world.alice)

    async with app_sessions() as s, s.begin():
        await s.execute(update(UserSession).values(revoked_at=utc_now()))
    assert (await client.get("/_test/whoami")).status_code == 401


def test_environment_is_required(monkeypatch: pytest.MonkeyPatch) -> None:
    """No silent dev mode: a deployment that forgot the variable does not start."""
    monkeypatch.delenv("BENCHPRESS_ENVIRONMENT", raising=False)
    with pytest.raises(ValidationError, match="environment"):
        load_settings()
    monkeypatch.setenv("BENCHPRESS_ENVIRONMENT", "dev")
    assert load_settings().environment == "dev"


def test_prod_requires_an_https_origin() -> None:
    with pytest.raises(ValidationError, match="allowed_origin"):
        Settings(
            environment="prod",
            csrf_secret=SecretStr("x" * 32),
            rate_limit_key_secret=SecretStr("y" * 32),
        )  # allowed_origin left at the http://localhost dev default


def test_cookie_is_strict_in_prod_and_plain_in_dev() -> None:
    prod = Settings(
        environment="prod",
        csrf_secret=SecretStr("x" * 32),
        rate_limit_key_secret=SecretStr("y" * 32),
        allowed_origin="https://bench.example",
    )
    dev = Settings(environment="dev")
    assert (prod.session_cookie_name, prod.session_cookie_secure) == ("__Host-session", True)
    assert (dev.session_cookie_name, dev.session_cookie_secure) == ("session", False)


async def test_the_created_session_does_not_hold_the_stamp(
    world: World, app_sessions: Sessions, settings: Settings
) -> None:
    """The trap CreatedSession warns about, checked on Postgres: the stamp is a SQL
    expression, so the ORM expires it on flush. If SQLAlchemy ever fetches it, this
    fails and the warning can go (security review of PR #15, finding 4)."""
    async with app_sessions() as s, s.begin():
        created = await sessions.create(
            s, world.alice, now=utc_now(), settings=settings, user_agent=None, ip=None
        )
        assert "reauthenticated_at" in inspect(created.session).unloaded
        window = settings.reauthentication_window
        remaining = await sessions.reauthentication_remaining_for(s, created.session.id, window)
        assert remaining == int(window.total_seconds())
