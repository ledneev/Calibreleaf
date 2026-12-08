import base64
import logging
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import timedelta
from typing import cast

import anyio
import httpx2
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient, Response
from pydantic import SecretStr
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker
from sqlalchemy.pool import AsyncAdaptedQueuePool

from benchpress_api.db import create_engine
from benchpress_api.main import create_app
from benchpress_api.models import (
    Membership,
    Organization,
    ProviderKey,
    ProviderKeyEvent,
    UserSession,
)
from benchpress_api.repositories.provider_keys import envelope
from benchpress_api.security.key_cipher import KeyConfigurationError, LocalKeyCipher, Sealed
from benchpress_api.services.key_rotation import rewrap_keys
from benchpress_api.settings import Settings

from world import SET_ORG, World, set_role, sign_in

Sessions = async_sessionmaker[AsyncSession]
CANARY = "deliberately-fake-tenant-api-key-canary"
SLOW = "deliberately-fake-slow-provider-key"
REPLACEMENT = "another-synthetic-groq-key"
MEMBER_FIELDS = {"provider", "status", "last_used_at"}
MANAGER_FIELDS = MEMBER_FIELDS | {"id", "revision", "label", "last4"}


@dataclass
class FakeProvider:
    arrived: anyio.Event = field(default_factory=anyio.Event)
    release: anyio.Event = field(default_factory=anyio.Event)
    second_arrived: anyio.Event = field(default_factory=anyio.Event)
    status: int = 200
    calls: int = 0

    async def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.calls += 1
        if self.calls == 2:
            self.second_arrived.set()
        assert request.url == "https://api.groq.com/openai/v1/models"
        secret = request.headers["Authorization"].removeprefix("Bearer ")
        if secret == SLOW:
            self.arrived.set()
            await self.release.wait()
        return httpx2.Response(
            self.status,
            headers={"x-upstream": secret, "Set-Cookie": f"unsafe={secret}"},
            extensions={"reason_phrase": secret.encode()},
            content=secret,
        )


@pytest.fixture
async def byok(
    settings: Settings, everyone: World
) -> AsyncIterator[tuple[FastAPI, FakeProvider, World]]:
    upstream = FakeProvider()
    app = create_app(settings, provider_transport=httpx2.MockTransport(upstream))
    async with app.router.lifespan_context(app):
        yield app, upstream, everyone


def browser(app: FastAPI) -> AsyncClient:
    return AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"Sec-Fetch-Site": "same-origin"},
    )


def keys(org_id: uuid.UUID) -> str:
    return f"/api/orgs/{org_id}/provider-keys"


def key_url(org_id: uuid.UUID, row: dict[str, object]) -> str:
    return f"{keys(org_id)}/groq/{row['id']}?expected_revision={row['revision']}"


async def save(
    browser: AsyncClient, org_id: uuid.UUID, headers: dict[str, str], key: str = CANARY
) -> Response:
    return await browser.post(
        keys(org_id), json={"provider": "groq", "api_key": key}, headers=headers
    )


def assert_error(response: Response, status: int, code: str) -> None:
    assert response.status_code == status, response.text
    assert response.json() == {"error": {"code": code}}
    assert response.headers["Cache-Control"] == "no-store"


@pytest.mark.anyio
async def test_rbac_and_revision_lifecycle(
    byok: tuple[FastAPI, FakeProvider, World], app_sessions: Sessions, worker_engine: AsyncEngine
) -> None:
    app, provider, world = byok
    async with browser(app) as owner, browser(app) as member, browser(app) as non_member:
        owner_headers = await sign_in(owner, "alice@example.com")
        member_headers = await sign_in(member, "carol@example.com")
        foreign_headers = await sign_in(non_member, "bob@example.com")
        path = keys(world.org_a)
        assert (await owner.get(path)).json() == []
        created = await save(owner, world.org_a, owner_headers)
        assert created.status_code == 201, created.text
        row = created.json()
        assert set(row) == MANAGER_FIELDS
        assert row["revision"] == 1 and row["last4"] == "nary" and row["status"] == "valid"
        assert set((await owner.get(path)).json()[0]) == MANAGER_FIELDS
        assert set((await member.get(path)).json()[0]) == MEMBER_FIELDS
        assert_error(await non_member.get(path), 404, "not_found")
        assert_error(await save(owner, world.org_a, {}), 403, "csrf_invalid")

        for client, headers, status, code in (
            (member, member_headers, 403, "forbidden"),
            (non_member, foreign_headers, 404, "not_found"),
        ):
            assert_error(await save(client, world.org_a, headers), status, code)
            assert_error(
                await client.put(
                    key_url(world.org_a, row), json={"api_key": SLOW}, headers=headers
                ),
                status,
                code,
            )
            assert_error(
                await client.delete(key_url(world.org_a, row), headers=headers), status, code
            )
        async with browser(app) as stranger:
            assert_error(await save(stranger, world.org_a, {}), 401, "not_authenticated")
        assert provider.calls == 1

        await set_role(app_sessions, world.org_a, world.carol, "admin")
        assert set((await member.get(path)).json()[0]) == MANAGER_FIELDS
        provider.status = 401
        assert_error(
            await member.put(
                key_url(world.org_a, row), json={"api_key": REPLACEMENT}, headers=member_headers
            ),
            422,
            "provider_key_rejected",
        )
        assert (await owner.get(path)).json() == [row]

        provider.status = 429
        changed = await member.put(
            key_url(world.org_a, row),
            json={"api_key": REPLACEMENT},
            headers=member_headers,
        )
        assert changed.status_code == 200, changed.text
        second = changed.json()
        assert second["id"] == row["id"] and second["revision"] == 2
        assert second["status"] == "unverified" and second["last_used_at"] is None
        assert_error(
            await owner.delete(key_url(world.org_a, row), headers=owner_headers),
            409,
            "provider_key_conflict",
        )
        assert (
            await member.delete(key_url(world.org_a, second), headers=member_headers)
        ).status_code == 204
        recreated = await save(member, world.org_a, member_headers)
        assert recreated.status_code == 201
        assert recreated.json()["id"] != row["id"] and recreated.json()["revision"] == 1

    async with worker_engine.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(world.org_a)})
        kinds = list(
            await conn.scalars(select(ProviderKeyEvent.event).order_by(ProviderKeyEvent.at))
        )
        assert sorted(kinds) == sorted(
            ["created", "verified", "rejected", "replaced", "deleted", "created"]
        )


@pytest.mark.anyio
async def test_body_validation_and_persisted_canary(
    byok: tuple[FastAPI, FakeProvider, World],
    superuser_database_url: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    app, provider, world = byok
    caplog.set_level(logging.DEBUG)
    raw = CANARY.encode()
    encoded = base64.b64encode(raw).decode()
    async with browser(app) as client:
        headers = await sign_in(client, "alice@example.com")
        path = keys(world.org_a)
        invalid = [
            {"provider": "groq", "api_key": CANARY + "\r\n"},
            {"provider": "groq", "api_key": {CANARY: CANARY}},
            {"provider": "groq", "api_key": CANARY, CANARY: True},
            {"provider": "groq", "api_key": "tiny"},
            {"provider": "groq", "api_key": CANARY * 30},
        ]
        for body in invalid:
            response = await client.post(path, json=body, headers=headers)
            assert_error(response, 422, "invalid_provider_key")
            assert CANARY not in response.text and CANARY not in str(response.headers)
        assert_error(
            await client.post(
                path, content=b"{" + raw, headers={**headers, "Content-Type": "application/json"}
            ),
            422,
            "invalid_provider_key",
        )
        assert_error(
            await client.post(path, json={"api_key": CANARY * 200}, headers=headers),
            413,
            "payload_too_large",
        )
        assert provider.calls == 0
        for response in (await save(client, world.org_a, headers), await client.get(path)):
            assert response.status_code in {200, 201}, response.text
            for value in (CANARY, encoded):
                assert value not in response.text and value not in str(response.headers)
    assert provider.calls == 1

    # A disposable DBA connection observes all stored columns, including private bytea
    # (hex in row_to_json). The separate RLS tests use the application and worker roles.
    engine = create_engine(superuser_database_url)
    try:
        async with engine.connect() as conn:
            tables = list(
                await conn.scalars(
                    text("select quote_ident(tablename) from pg_tables where schemaname = 'public'")
                )
            )
            assert {"provider_keys", "provider_key_events", "job_queue"} <= set(tables)
            assert await conn.scalar(select(func.count()).select_from(ProviderKey)) == 1
            assert await conn.scalar(select(func.count()).select_from(ProviderKeyEvent)) == 2
            key = (await conn.execute(select(ProviderKey.__table__))).one()
            cipher = cast(LocalKeyCipher, app.state.key_cipher)
            assert (
                cipher.open(
                    world.org_a,
                    key.id,
                    "groq",
                    Sealed(
                        key.ciphertext, key.nonce, key.wrapped_dek, key.dek_nonce, key.kek_version
                    ),
                )
                == CANARY
            )
            for table in tables:
                values = await conn.scalars(
                    text(f"select row_to_json(t)::text from public.{table} t")
                )
                for item in values:
                    assert all(
                        value not in item
                        for value in (CANARY, encoded, raw.hex(), encoded.encode().hex())
                    )
    finally:
        await engine.dispose()
    assert CANARY not in caplog.text and encoded not in caplog.text


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("change", "upstream_status", "status", "code"),
    [
        ("demote", 200, 403, "forbidden"),
        ("remove", 401, 404, "not_found"),
        ("revoke", 401, 401, "not_authenticated"),
        ("csrf", 200, 409, "provider_key_authorization_changed"),
    ],
)
async def test_provider_check_releases_pool_and_rechecks_authorization(
    byok: tuple[FastAPI, FakeProvider, World],
    settings: Settings,
    app_sessions: Sessions,
    worker_engine: AsyncEngine,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
    upstream_status: int,
    status: int,
    code: str,
) -> None:
    app, provider, world = byok
    provider.status = upstream_status
    await set_role(app_sessions, world.org_a, world.carol, "admin")
    async with browser(app) as admin, browser(app) as owner:
        headers = await sign_in(admin, "carol@example.com")
        await sign_in(owner, "alice@example.com")
        results: list[Response] = []

        async def attempt() -> None:
            results.append(await save(admin, world.org_a, headers, SLOW))

        with anyio.fail_after(4):
            async with anyio.create_task_group() as group:
                group.start_soon(attempt)
                await provider.arrived.wait()
                factory = cast(Sessions, app.state.session_factory)
                engine = cast(AsyncEngine, factory.kw["bind"])
                assert cast(AsyncAdaptedQueuePool, engine.pool).checkedout() == 0
                assert (await owner.get(keys(world.org_a))).json() == []
                if change == "demote":
                    await set_role(app_sessions, world.org_a, world.carol, "member")
                elif change == "remove":
                    async with app_sessions() as session, session.begin():
                        await session.execute(SET_ORG, {"v": str(world.org_a)})
                        await session.execute(
                            delete(Membership).where(
                                Membership.org_id == world.org_a, Membership.user_id == world.carol
                            )
                        )
                elif change == "revoke":
                    async with app_sessions() as session, session.begin():
                        await session.execute(
                            update(UserSession)
                            .where(UserSession.user_id == world.carol)
                            .values(revoked_at=func.clock_timestamp())
                        )
                else:
                    monkeypatch.setattr(settings, "csrf_secret", SecretStr("new-test-csrf-secret"))
                provider.release.set()
        assert_error(results[0], status, code)
        assert provider.calls == 1
        assert (await owner.get(keys(world.org_a))).json() == []
    async with worker_engine.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(world.org_a)})
        assert list(await conn.scalars(select(ProviderKeyEvent.id))) == []


@pytest.mark.anyio
async def test_key_mutations_require_recent_authentication(
    byok: tuple[FastAPI, FakeProvider, World], app_sessions: Sessions, worker_engine: AsyncEngine
) -> None:
    app, provider, world = byok
    async with browser(app) as owner:
        headers = await sign_in(owner, "alice@example.com")
        original = await save(owner, world.org_a, headers)
        assert original.status_code == 201
        row = original.json()
        async with app_sessions() as session, session.begin():
            await session.execute(
                update(UserSession)
                .where(UserSession.user_id == world.alice)
                .values(reauthenticated_at=func.clock_timestamp() - timedelta(days=1))
            )
        path = key_url(world.org_a, row)
        for response in (
            await save(owner, world.org_a, headers, REPLACEMENT),
            await owner.put(path, json={"api_key": REPLACEMENT}, headers=headers),
            await owner.delete(path, headers=headers),
        ):
            assert_error(response, 403, "reauthentication_required")
        assert provider.calls == 1
        assert (await owner.get(keys(world.org_a))).json() == [row]
    async with worker_engine.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(world.org_a)})
        events = await conn.scalars(select(ProviderKeyEvent.event).order_by(ProviderKeyEvent.event))
        assert list(events) == ["created", "verified"]


@pytest.mark.anyio
async def test_one_org_cannot_use_all_provider_slots(
    byok: tuple[FastAPI, FakeProvider, World],
) -> None:
    app, provider, world = byok
    results: list[int] = []
    async with browser(app) as owner, browser(app) as other_owner:
        headers = await sign_in(owner, "alice@example.com")
        other_headers = await sign_in(other_owner, "bob@example.com")

        async def hold_slot() -> None:
            results.append((await save(owner, world.org_a, headers, SLOW)).status_code)

        with anyio.fail_after(4):
            async with anyio.create_task_group() as group:
                group.start_soon(hold_slot)
                group.start_soon(hold_slot)
                await provider.second_arrived.wait()
                excess = await save(owner, world.org_a, headers)
                assert_error(excess, 503, "provider_key_checks_busy")
                assert excess.headers["Retry-After"] == "1"
                assert provider.calls == 2
                assert (await owner.get(keys(world.org_a))).json() == []
                unrelated = await save(other_owner, world.org_b, other_headers)
                assert unrelated.status_code == 201 and unrelated.json()["status"] == "valid"
                provider.release.set()
        assert sorted(results) == [201, 409]
        assert provider.calls == 3


@pytest.mark.anyio
async def test_slow_body_loses_role_before_provider_is_called(
    byok: tuple[FastAPI, FakeProvider, World], app_sessions: Sessions
) -> None:
    app, provider, world = byok
    await set_role(app_sessions, world.org_a, world.carol, "admin")
    async with browser(app) as client:
        headers = await sign_in(client, "carol@example.com")

        async def body() -> AsyncIterator[bytes]:
            yield b'{"provider":"groq",'
            await set_role(app_sessions, world.org_a, world.carol, "member")
            yield b'"api_key":"test-key"}'

        result = await client.post(
            keys(world.org_a),
            content=body(),
            headers={**headers, "Content-Type": "application/json"},
        )
    assert_error(result, 403, "forbidden")
    assert provider.calls == 0


@pytest.mark.anyio
async def test_reauth_expires_while_final_transaction_waits_for_the_org_lock(
    byok: tuple[FastAPI, FakeProvider, World], app_sessions: Sessions, settings: Settings
) -> None:
    app, provider, world = byok
    async with browser(app) as client:
        headers = await sign_in(client, "alice@example.com")
        results: list[Response] = []

        async def attempt() -> None:
            results.append(await save(client, world.org_a, headers, SLOW))

        with anyio.fail_after(8):
            async with anyio.create_task_group() as group:
                group.start_soon(attempt)
                await provider.arrived.wait()
                async with app_sessions() as lock, lock.begin():
                    await lock.execute(SET_ORG, {"v": str(world.org_a)})
                    await lock.scalar(
                        select(Organization.id)
                        .where(Organization.id == world.org_a)
                        .with_for_update()
                    )
                    async with app_sessions() as session, session.begin():
                        await session.execute(
                            update(UserSession)
                            .where(UserSession.user_id == world.alice)
                            .values(
                                reauthenticated_at=func.clock_timestamp()
                                - (settings.reauthentication_window - timedelta(seconds=2))
                            )
                        )
                    provider.release.set()
                    blocker = await lock.scalar(select(func.pg_backend_pid()))
                    while not await lock.scalar(  # noqa: ASYNC110 - observes an external DB lock
                        text(
                            "select exists (select 1 from pg_stat_activity"
                            " where :blocker = any(pg_blocking_pids(pid)))"
                        ),
                        {"blocker": blocker},
                    ):
                        await anyio.sleep(0.02)
                    await anyio.sleep(2.1)
        assert_error(results[0], 409, "provider_key_reauth_expired")
        assert provider.calls == 1
        assert (await client.get(keys(world.org_a))).json() == []


@pytest.mark.anyio
@pytest.mark.parametrize("delete_first", [False, True])
async def test_competing_creates_observe_absence_at_commit(
    byok: tuple[FastAPI, FakeProvider, World], delete_first: bool
) -> None:
    app, provider, world = byok
    async with browser(app) as owner:
        headers = await sign_in(owner, "alice@example.com")
        results: list[Response] = []

        fast_id: str | None = None

        async def slow() -> None:
            results.append(await save(owner, world.org_a, headers, SLOW))

        with anyio.fail_after(4):
            async with anyio.create_task_group() as group:
                group.start_soon(slow)
                await provider.arrived.wait()
                fast = await save(owner, world.org_a, headers)
                assert fast.status_code == 201
                fast_id = fast.json()["id"]
                if delete_first:
                    removed = await owner.delete(key_url(world.org_a, fast.json()), headers=headers)
                    assert removed.status_code == 204
                provider.release.set()
        if delete_first:
            assert results[0].status_code == 201
            assert results[0].json()["id"] != fast_id
        else:
            assert_error(results[0], 409, "provider_key_conflict")
        assert provider.calls == 2


@pytest.mark.anyio
async def test_parallel_replacement_and_rotation_leave_one_readable_revision(
    byok: tuple[FastAPI, FakeProvider, World], app_sessions: Sessions
) -> None:
    app, provider, world = byok
    old = LocalKeyCipher(1, {1: b"a" * 32})
    new = LocalKeyCipher(2, {1: b"a" * 32, 2: b"b" * 32})
    app.state.key_cipher = old
    async with browser(app) as owner:
        headers = await sign_in(owner, "alice@example.com")
        initial = await save(owner, world.org_a, headers)
        assert initial.status_code == 201
        row = initial.json()
        url = key_url(world.org_a, row)
        app.state.key_cipher = new
        results: list[Response] = []

        async def slow() -> None:
            results.append(await owner.put(url, json={"api_key": SLOW}, headers=headers))

        async def rotate() -> None:
            state = await rewrap_keys(app_sessions, world.org_a, new)
            assert state.remaining_non_current == 0

        with anyio.fail_after(4):
            async with anyio.create_task_group() as group:
                group.start_soon(slow)
                await provider.arrived.wait()
                group.start_soon(rotate)
                replaced = await owner.put(url, json={"api_key": REPLACEMENT}, headers=headers)
                assert replaced.status_code == 200
                provider.release.set()
        assert_error(results[0], 409, "provider_key_conflict")
    async with app_sessions() as session, session.begin():
        await session.execute(SET_ORG, {"v": str(world.org_a)})
        key = (
            await session.execute(select(ProviderKey).where(ProviderKey.org_id == world.org_a))
        ).scalar_one()
        assert key.revision == 2 and key.kek_version == 2
        assert (
            LocalKeyCipher(2, {2: b"b" * 32}).open(world.org_a, key.id, key.provider, envelope(key))
            == REPLACEMENT
        )


def test_production_requires_configured_kek(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings(
        environment="prod",
        allowed_origin="https://benchpress.example.test",
        csrf_secret=SecretStr("x" * 32),
        rate_limit_key_secret=SecretStr("y" * 32),
    )
    monkeypatch.delenv("BENCHPRESS_KEK_CURRENT_VERSION", raising=False)
    with pytest.raises(KeyConfigurationError):
        create_app(settings)
    monkeypatch.setenv("BENCHPRESS_KEK_CURRENT_VERSION", "1")
    monkeypatch.setenv("BENCHPRESS_KEK_1", base64.b64encode(b"a" * 32).decode())
    assert create_app(settings).state.key_cipher.current_version == 1
