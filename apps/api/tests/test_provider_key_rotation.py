import base64
import io
import uuid

import anyio
import pytest
from pydantic import SecretStr
from sqlalchemy import delete, insert, select, text, update
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from benchpress_api import cli
from benchpress_api.db import SET_LOCAL
from benchpress_api.models import ProviderKey, ProviderKeyEvent, User
from benchpress_api.repositories.provider_keys import envelope, read_snapshot
from benchpress_api.security.key_cipher import LocalKeyCipher, Sealed
from benchpress_api.services.key_rotation import rewrap_keys
from benchpress_api.settings import Settings

from world import SET_ORG, World

pytestmark = pytest.mark.anyio
Sessions = async_sessionmaker[AsyncSession]
CANARY = SecretStr("provider-key-rotation-canary")
OLD = LocalKeyCipher(1, {1: b"a" * 32})
NEW = LocalKeyCipher(2, {1: b"a" * 32, 2: b"b" * 32})


async def _seed(
    db: Sessions, org: uuid.UUID, *, actor: uuid.UUID | None = None
) -> tuple[uuid.UUID, Sealed]:
    key_id = uuid.uuid4()
    sealed = OLD.seal(org, key_id, "groq", CANARY)
    async with db() as session, session.begin():
        await session.execute(SET_ORG, {"v": str(org)})
        session.add(
            ProviderKey(
                id=key_id,
                org_id=org,
                created_by=actor,
                provider="groq",
                label="Groq",
                last4="nary",
                status="valid",
                ciphertext=sealed.ciphertext,
                nonce=sealed.nonce,
                wrapped_dek=sealed.wrapped_dek,
                dek_nonce=sealed.dek_nonce,
                kek_version=sealed.kek_version,
            )
        )
    return key_id, sealed


async def _read(db: Sessions, org: uuid.UUID) -> ProviderKey:
    async with db() as session, session.begin():
        await session.execute(SET_ORG, {"v": str(org)})
        return (
            await session.execute(select(ProviderKey).where(ProviderKey.org_id == org))
        ).scalar_one()


async def test_cli_rewraps_only_the_named_org_and_can_resume(
    world: World, app_sessions: Sessions, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    key_id, old = await _seed(app_sessions, world.org_a)
    await _seed(app_sessions, world.org_b)
    monkeypatch.setenv("BENCHPRESS_KEK_CURRENT_VERSION", "2")
    monkeypatch.setenv("BENCHPRESS_KEK_1", base64.b64encode(b"a" * 32).decode())
    monkeypatch.setenv("BENCHPRESS_KEK_2", base64.b64encode(b"b" * 32).decode())
    out, err = io.StringIO(), io.StringIO()
    args = ["rewrap-keys", "--org-id", str(world.org_a)]
    assert await cli.run(args, settings=settings, stdout=out, stderr=err) == 0
    assert await cli.run(args, settings=settings, stdout=out, stderr=err) == 0
    assert "rewrapped=1" in out.getvalue()
    assert "already_current=1" in out.getvalue()
    assert "remaining_non_current=0" in out.getvalue()
    assert err.getvalue() == ""
    row = await _read(app_sessions, world.org_a)
    assert (row.id, row.revision, row.ciphertext, row.nonce) == (
        key_id,
        1,
        old.ciphertext,
        old.nonce,
    )
    assert (
        LocalKeyCipher(2, {2: b"b" * 32}).open(world.org_a, key_id, "groq", envelope(row))
        == CANARY.get_secret_value()
    )
    assert (await _read(app_sessions, world.org_b)).kek_version == 1


async def test_rotation_rolls_back_on_interruption_before_resuming(
    world: World, app_sessions: Sessions, monkeypatch: pytest.MonkeyPatch
) -> None:
    await _seed(app_sessions, world.org_a)
    await _seed(app_sessions, world.org_b)
    await rewrap_keys(app_sessions, world.org_a, NEW)

    def interrupted(*args: object) -> Sealed:
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(NEW, "rewrap", interrupted)
        with pytest.raises(KeyboardInterrupt):
            await rewrap_keys(app_sessions, world.org_b, NEW)
    assert (await _read(app_sessions, world.org_a)).kek_version == 2
    assert (await _read(app_sessions, world.org_b)).kek_version == 1
    bad = await rewrap_keys(app_sessions, world.org_b, LocalKeyCipher(2, {2: b"b" * 32}))
    assert (bad.unreadable, bad.remaining_non_current) == (1, 1)
    assert (await rewrap_keys(app_sessions, world.org_b, NEW)).rewrapped == 1
    stale = await rewrap_keys(app_sessions, world.org_b, OLD)
    assert (stale.rewrapped, stale.failed, stale.remaining_non_current) == (0, 1, 1)


async def test_parallel_rewraps_serialize_on_the_key(world: World, app_sessions: Sessions) -> None:
    await _seed(app_sessions, world.org_a)
    counts: list[int] = []

    async def rotate() -> None:
        counts.append((await rewrap_keys(app_sessions, world.org_a, NEW)).rewrapped)

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(rotate)
        tasks.start_soon(rotate)
    assert sorted(counts) == [0, 1]


async def test_global_user_removal_cannot_rewrite_byok_history_in_another_tenant(
    world: World, app_sessions: Sessions, worker_engine: AsyncEngine
) -> None:
    key_id, _ = await _seed(app_sessions, world.org_b, actor=world.carol)
    async with app_sessions() as session, session.begin():
        await session.execute(SET_ORG, {"v": str(world.org_b)})
        await session.execute(SET_LOCAL, {"name": "app.user_id", "value": str(world.carol)})
        await session.execute(
            insert(ProviderKeyEvent)
            .inline()
            .values(
                id=uuid.uuid4(),
                org_id=world.org_b,
                key_id=key_id,
                provider="groq",
                actor_user_id=world.carol,
                event="created",
                kek_version=1,
            )
        )
    async with app_sessions() as session, session.begin():
        await session.execute(SET_ORG, {"v": str(world.org_a)})
        removed = await session.scalar(
            delete(User).where(User.id == world.carol).returning(User.id)
        )
        assert removed == world.carol
    assert (await _read(app_sessions, world.org_b)).created_by == world.carol
    async with worker_engine.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(world.org_b)})
        assert (
            await conn.scalar(
                select(ProviderKeyEvent.actor_user_id).where(ProviderKeyEvent.key_id == key_id)
            )
            == world.carol
        )


async def test_audit_cannot_claim_a_different_or_cross_tenant_actor(
    world: World, app_sessions: Sessions, worker_engine: AsyncEngine
) -> None:
    key_id, _ = await _seed(app_sessions, world.org_a)
    event = (
        insert(ProviderKeyEvent)
        .inline()
        .values(
            id=uuid.uuid4(),
            org_id=world.org_a,
            key_id=key_id,
            provider="groq",
            actor_user_id=world.bob,
            event="verified",
            kek_version=1,
        )
    )
    for claimed_context in (world.alice, world.bob):
        async with app_sessions() as session, session.begin():
            await session.execute(SET_ORG, {"v": str(world.org_a)})
            await session.execute(SET_LOCAL, {"name": "app.user_id", "value": str(claimed_context)})
            with pytest.raises(ProgrammingError, match="row-level security"):
                await session.execute(event)
    async with worker_engine.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(world.org_a)})
        with pytest.raises(ProgrammingError, match="row-level security"):
            await conn.execute(event)
    async with worker_engine.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(world.org_a)})
        await conn.execute(event.values(actor_user_id=None))
        assert await conn.scalar(select(ProviderKeyEvent.id)) is not None


async def test_provider_keys_and_audit_follow_tenant_context_and_appending_grants(
    world: World, app_sessions: Sessions, worker_engine: AsyncEngine
) -> None:
    key_a, _ = await _seed(app_sessions, world.org_a)
    key_b, _ = await _seed(app_sessions, world.org_b)
    async with app_sessions() as session, session.begin():
        assert list(await session.scalars(select(ProviderKey.id))) == []
        await session.execute(SET_ORG, {"v": str(world.org_a)})
        await session.execute(SET_LOCAL, {"name": "app.user_id", "value": str(world.alice)})
        assert list(await session.scalars(select(ProviderKey.id))) == [key_a]
        assert (
            list(
                await session.scalars(
                    update(ProviderKey)
                    .where(ProviderKey.id == key_b)
                    .values(status="invalid")
                    .returning(ProviderKey.id)
                )
            )
            == []
        )
        await session.execute(
            insert(ProviderKeyEvent)
            .inline()
            .values(
                id=uuid.uuid4(),
                org_id=world.org_a,
                key_id=key_a,
                actor_user_id=world.alice,
                provider="groq",
                event="deleted",
                kek_version=1,
            )
        )
        await session.execute(delete(ProviderKey).where(ProviderKey.id == key_a))
    async with app_sessions() as session, session.begin():
        with pytest.raises(ProgrammingError, match="permission denied"):
            await session.execute(delete(ProviderKeyEvent))
    async with worker_engine.begin() as conn:
        assert list(await conn.scalars(select(ProviderKeyEvent.key_id))) == []
        await conn.execute(SET_ORG, {"v": str(world.org_a)})
        assert list(await conn.scalars(select(ProviderKeyEvent.key_id))) == [key_a]
        assert list(await conn.scalars(select(ProviderKey.id))) == []
        await conn.execute(SET_ORG, {"v": str(world.org_b)})
        assert list(await conn.scalars(select(ProviderKeyEvent.key_id))) == []
        assert list(await conn.scalars(select(ProviderKey.id))) == [key_b]
    async with AsyncSession(worker_engine) as worker, worker.begin():
        assert await read_snapshot(worker, world.org_b, "groq") is None
        await worker.execute(SET_ORG, {"v": str(world.org_b)})
        snapshot = await read_snapshot(worker, world.org_b, "groq")
        assert snapshot is not None
        assert (snapshot.id, snapshot.revision, snapshot.status) == (key_b, 1, "valid")
        assert (
            OLD.open(world.org_b, snapshot.id, "groq", snapshot.sealed) == CANARY.get_secret_value()
        )
    async with worker_engine.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(world.org_b)})
        with pytest.raises(ProgrammingError, match="permission denied"):
            await conn.execute(text("update provider_keys set wrapped_dek = wrapped_dek"))
    async with worker_engine.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(world.org_b)})
        with pytest.raises(ProgrammingError, match="row-level security"):
            await conn.execute(
                insert(ProviderKeyEvent)
                .inline()
                .values(
                    id=uuid.uuid4(),
                    org_id=world.org_a,
                    key_id=key_a,
                    provider="groq",
                    event="marked_invalid",
                    kek_version=1,
                )
            )
