import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import cast

from sqlalchemy import delete, func, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from benchpress_api.models import Job
from benchpress_api.run_settings import RunSettings


@dataclass(frozen=True, slots=True)
class Claim:
    id: uuid.UUID
    org_id: uuid.UUID
    cell_id: uuid.UUID
    token: int
    attempts: int
    takeover: bool


async def database_time(conn: AsyncConnection) -> datetime:
    return cast(datetime, await conn.scalar(select(func.clock_timestamp())))


def _due(now: datetime):
    return (Job.run_after <= now) & or_(
        Job.state == "queued", (Job.state == "running") & (Job.lease_until <= now)
    )


def _live(now: datetime):
    return (Job.state == "running") & (Job.lease_until > now)


async def _lock_org(conn: AsyncConnection, org_id: uuid.UUID) -> None:
    await conn.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:org, 0))"), {"org": str(org_id)}
    )


async def claim(engine: AsyncEngine, settings: RunSettings) -> Claim | None:
    # This first snapshot ranks candidates. Each organization is then checked again
    # under its own advisory lock, in a fresh transaction.
    async with engine.connect() as conn:
        snapshot = await database_time(conn)
        live = (
            select(Job.org_id, func.count().label("active"))
            .where(_live(snapshot))
            .group_by(Job.org_id)
            .subquery()
        )
        active = func.coalesce(live.c.active, 0)
        organizations = (
            await conn.scalars(
                select(Job.org_id)
                .outerjoin(live, live.c.org_id == Job.org_id)
                .where(_due(snapshot), active < settings.max_running_per_org)
                .group_by(Job.org_id, active)
                .order_by(active, func.min(Job.created_at), Job.org_id)
            )
        ).all()

    for org_id in organizations:
        async with engine.begin() as conn:
            candidate = await _claim_for_org(conn, org_id, settings)
        if candidate is not None:
            return candidate
    return None


async def _claim_for_org(
    conn: AsyncConnection, org_id: uuid.UUID, settings: RunSettings
) -> Claim | None:
    await _lock_org(conn, org_id)
    selection_time = await database_time(conn)
    row = (
        await conn.execute(
            select(Job.id, Job.cell_id, Job.state, Job.claim_token, Job.attempts)
            .where(Job.org_id == org_id, _due(selection_time))
            .order_by(Job.created_at, Job.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
    ).one_or_none()
    if row is None:
        return None

    now = await database_time(conn)
    live = await conn.scalar(select(func.count()).where(Job.org_id == org_id, _live(now)))
    if live is not None and live >= settings.max_running_per_org:
        return None
    job_id, cell_id, state, token, attempts = row.tuple()
    takeover = state == "running"
    result = await conn.execute(
        update(Job)
        .where(Job.id == job_id, Job.org_id == org_id, _due(now))
        .values(
            state="running",
            claim_token=token + 1,
            attempts=attempts + int(takeover),
            lease_until=now + timedelta(seconds=settings.job_lease_seconds),
        )
    )
    if result.rowcount != 1:
        return None
    return Claim(job_id, org_id, cell_id, token + 1, attempts + int(takeover), takeover)


def owned(job: Claim):
    return (
        (Job.id == job.id)
        & (Job.org_id == job.org_id)
        & (Job.cell_id == job.cell_id)
        & (Job.claim_token == job.token)
        & (Job.state == "running")
    )


async def heartbeat(engine: AsyncEngine, job: Claim, settings: RunSettings) -> bool:
    async with engine.begin() as conn:
        return await _heartbeat(conn, job, settings)


async def _heartbeat(conn: AsyncConnection, job: Claim, settings: RunSettings) -> bool:
    await _lock_org(conn, job.org_id)
    locked = await conn.scalar(select(Job.id).where(owned(job)).with_for_update())
    if locked is None:
        return False
    now = await database_time(conn)
    result = await conn.execute(
        update(Job)
        .where(owned(job), _live(now))
        .values(lease_until=now + timedelta(seconds=settings.job_lease_seconds))
    )
    return result.rowcount == 1


async def cleanup(engine: AsyncEngine, settings: RunSettings) -> None:
    async with engine.begin() as conn:
        finished = (
            select(Job.id)
            .where(Job.state.in_(("done", "failed")))
            .order_by(Job.created_at, Job.id)
            .limit(settings.job_cleanup_batch_size)
            .with_for_update(skip_locked=True)
        )
        await conn.execute(delete(Job).where(Job.id.in_(finished)))
