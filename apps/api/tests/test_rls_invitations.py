"""Row-level security on invitations (ADR-0004, "Принятие приглашения под RLS").

The org policy covers everything inside an organization; the token policy lets whoever
holds a token read exactly that row, and nothing else, before the organization is known.
"""

import hashlib
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from benchpress_api.models import Invitation

from world import World

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("clean_db")]

SET_CONFIG = text("select set_config(:name, :value, true)")
NOW = datetime(2026, 11, 10, tzinfo=UTC)


async def _set(session: AsyncSession, name: str, value: str) -> None:
    await session.execute(SET_CONFIG, {"name": name, "value": value})


def _hash(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


async def _invite(
    sessions: async_sessionmaker[AsyncSession], org_id: uuid.UUID, token: str
) -> uuid.UUID:
    invitation_id = uuid.uuid4()
    async with sessions() as s, s.begin():
        await _set(s, "app.org_id", str(org_id))
        s.add(
            Invitation(
                id=invitation_id,
                org_id=org_id,
                email="new@example.com",
                role="member",
                token_hash=_hash(token),
                created_at=NOW,
                expires_at=NOW + timedelta(days=7),
            )
        )
    return invitation_id


async def _visible(session: AsyncSession) -> list[uuid.UUID]:
    return list((await session.scalars(select(Invitation.id))).all())


@pytest.fixture
async def two_invitations(
    world: World, app_sessions: async_sessionmaker[AsyncSession]
) -> tuple[uuid.UUID, uuid.UUID]:
    return (
        await _invite(app_sessions, world.org_a, "token-a"),
        await _invite(app_sessions, world.org_b, "token-b"),
    )


async def test_without_context_nothing_is_visible(
    two_invitations: tuple[uuid.UUID, uuid.UUID], app_sessions: async_sessionmaker[AsyncSession]
) -> None:
    async with app_sessions() as s:
        assert await _visible(s) == []


async def test_org_context_sees_only_its_invitations(
    world: World,
    two_invitations: tuple[uuid.UUID, uuid.UUID],
    app_sessions: async_sessionmaker[AsyncSession],
) -> None:
    async with app_sessions() as s, s.begin():
        await _set(s, "app.org_id", str(world.org_a))
        assert await _visible(s) == [two_invitations[0]]


async def test_token_hash_shows_exactly_its_row_without_org_context(
    two_invitations: tuple[uuid.UUID, uuid.UUID], app_sessions: async_sessionmaker[AsyncSession]
) -> None:
    async with app_sessions() as s, s.begin():
        await _set(s, "app.invite_token_hash", _hash("token-b").hex())
        assert await _visible(s) == [two_invitations[1]]

    async with app_sessions() as s, s.begin():
        await _set(s, "app.invite_token_hash", _hash("guessed").hex())
        assert await _visible(s) == []

    async with app_sessions() as s, s.begin():
        await _set(s, "app.invite_token_hash", "")  # empty means unset, not an error
        assert await _visible(s) == []


async def test_token_hash_alone_cannot_write(
    world: World,
    two_invitations: tuple[uuid.UUID, uuid.UUID],
    app_sessions: async_sessionmaker[AsyncSession],
) -> None:
    async with app_sessions() as s, s.begin():
        await _set(s, "app.invite_token_hash", _hash("token-a").hex())
        result = await s.execute(
            update(Invitation)
            .where(Invitation.id == two_invitations[0])
            .values(accepted_at=NOW)
            .execution_options(synchronize_session=False)
        )
        assert result.rowcount == 0  # type: ignore[attr-defined]

    with pytest.raises(DBAPIError, match="row-level security"):
        async with app_sessions() as s, s.begin():
            await _set(s, "app.invite_token_hash", _hash("token-a").hex())
            s.add(
                Invitation(
                    org_id=world.org_a,
                    email="x@example.com",
                    role="member",
                    token_hash=_hash("forged"),
                    created_at=NOW,
                    expires_at=NOW,
                )
            )


async def test_other_org_context_cannot_insert_or_update_rows(
    world: World,
    two_invitations: tuple[uuid.UUID, uuid.UUID],
    app_sessions: async_sessionmaker[AsyncSession],
) -> None:
    async with app_sessions() as s, s.begin():
        await _set(s, "app.org_id", str(world.org_b))
        result = await s.execute(
            update(Invitation)
            .where(Invitation.id == two_invitations[0])
            .values(revoked_at=NOW)
            .execution_options(synchronize_session=False)
        )
        assert result.rowcount == 0  # type: ignore[attr-defined]
        count = await s.scalar(select(func.count()).select_from(Invitation))
        assert count == 1

    with pytest.raises(DBAPIError, match="row-level security"):
        async with app_sessions() as s, s.begin():
            await _set(s, "app.org_id", str(world.org_b))
            s.add(
                Invitation(
                    org_id=world.org_a,
                    email="x@example.com",
                    role="member",
                    token_hash=_hash("cross-tenant"),
                    created_at=NOW,
                    expires_at=NOW,
                )
            )
