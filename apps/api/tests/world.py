"""Two organizations and three users, seeded as benchpress_app with the right context."""

import secrets
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from urllib.parse import urlsplit

from httpx import AsyncClient, Response
from sqlalchemy import insert, text, update
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from benchpress_api.clock import utc_now
from benchpress_api.models import (
    Dataset,
    DatasetItem,
    Experiment,
    ExperimentCell,
    Invitation,
    Job,
    Membership,
    Organization,
    Project,
    Prompt,
    PromptVersion,
    Result,
    User,
)
from benchpress_api.services.sessions import hash_token

PASSWORD = "correct horse battery staple"

# make_client fixture: (client_ip="203.0.113.7", **setting_overrides) -> AsyncClient
ClientFactory = Callable[..., Awaitable[AsyncClient]]


async def login(client: AsyncClient, email: str, password: str = PASSWORD) -> Response:
    return await client.post("/api/auth/login", json={"email": email, "password": password})


async def sign_in(client: AsyncClient, email: str, password: str = PASSWORD) -> dict[str, str]:
    """Log in and return the headers an authenticated SPA request carries."""
    response = await login(client, email, password)
    assert response.status_code == 200, response.text
    return {"X-CSRF-Token": response.json()["csrf_token"]}


@dataclass(frozen=True)
class World:
    org_a: uuid.UUID
    org_b: uuid.UUID
    alice: uuid.UUID  # owner of A only
    bob: uuid.UUID  # owner of B only
    carol: uuid.UUID  # member of A and B


async def seed_world(sessions: async_sessionmaker[AsyncSession]) -> World:
    w = World(*(uuid.uuid4() for _ in range(5)))
    async with sessions() as s, s.begin():
        s.add_all(
            User(id=uid, email=f"{name}@example.com", password_hash="x")
            for uid, name in ((w.alice, "alice"), (w.bob, "bob"), (w.carol, "carol"))
        )
    for org_id, name, owner in ((w.org_a, "A", w.alice), (w.org_b, "B", w.bob)):
        async with sessions() as s, s.begin():
            # Inserting under the organization's own context exercises the INSERT policies.
            await s.execute(text("select set_config('app.org_id', :v, true)"), {"v": str(org_id)})
            s.add(Organization(id=org_id, name=name))
            await s.flush()
            s.add_all(
                [
                    Membership(org_id=org_id, user_id=owner, role="owner"),
                    Membership(org_id=org_id, user_id=w.carol, role="member"),
                ]
            )
    return w


async def set_password_hash(
    sessions: async_sessionmaker[AsyncSession], user_id: uuid.UUID, password_hash: str
) -> None:
    async with sessions() as s, s.begin():
        await s.execute(update(User).where(User.id == user_id).values(password_hash=password_hash))


async def set_role(
    sessions: async_sessionmaker[AsyncSession], org_id: uuid.UUID, user_id: uuid.UUID, role: str
) -> None:
    """Change a membership role directly, under the organization's own context."""
    async with sessions() as s, s.begin():
        await s.execute(text("select set_config('app.org_id', :v, true)"), {"v": str(org_id)})
        await s.execute(
            update(Membership)
            .where(Membership.org_id == org_id, Membership.user_id == user_id)
            .values(role=role)
        )


def invitations_url(org_id: uuid.UUID) -> str:
    return f"/api/orgs/{org_id}/invitations"


async def invite(client: AsyncClient, world: World, headers: dict[str, str], email: str) -> Any:
    """Invite into org A as the signed-in user; returns the 201 body (invitation + link)."""
    response = await client.post(
        invitations_url(world.org_a), json={"email": email}, headers=headers
    )
    assert response.status_code == 201, response.text
    return response.json()


def token_of(link: str) -> str:
    fragment = urlsplit(link).fragment
    assert fragment.startswith("token=")
    return fragment.removeprefix("token=")


async def add_member(
    sessions: async_sessionmaker[AsyncSession], org_id: uuid.UUID, user_id: uuid.UUID, role: str
) -> None:
    """Add a membership directly, under the organization's own context."""
    async with sessions() as s, s.begin():
        await s.execute(text("select set_config('app.org_id', :v, true)"), {"v": str(org_id)})
        s.add(Membership(org_id=org_id, user_id=user_id, role=role))


async def legacy_invitation(
    sessions: async_sessionmaker[AsyncSession],
    org_id: uuid.UUID,
    email: str,
    role: str,
    invited_by: uuid.UUID,
    *,
    token: str | None = None,
) -> uuid.UUID:
    """A pending invitation with a role above member, as created before invitations became
    member-only (ADR-0004). The API cannot create one any more; rows may remain."""
    invitation_id = uuid.uuid4()
    now = utc_now()
    async with sessions() as s, s.begin():
        await s.execute(text("select set_config('app.org_id', :v, true)"), {"v": str(org_id)})
        s.add(
            Invitation(
                id=invitation_id,
                org_id=org_id,
                email=email,
                role=role,
                token_hash=hash_token(token or secrets.token_urlsafe(32)),
                invited_by=invited_by,
                created_at=now,
                expires_at=now + timedelta(days=1),
            )
        )
    return invitation_id


SET_ORG = text("select set_config('app.org_id', :v, true)")


@dataclass(frozen=True)
class Run:
    """One experiment with one cell over a dataset, and its queued job."""

    org_id: uuid.UUID
    project: uuid.UUID
    dataset: uuid.UUID
    prompt: uuid.UUID
    version: uuid.UUID
    experiment: uuid.UUID
    cell: uuid.UUID
    job: uuid.UUID
    items: int


async def seed_run(
    sessions: async_sessionmaker[AsyncSession],
    org_id: uuid.UUID,
    created_by: uuid.UUID,
    *,
    items: int = 2,
    user_template: str = "Q: {{q}}",
    checks: tuple[dict[str, str], ...] = (),
) -> Run:
    """A project, a dataset of `items` items with column q, a prompt version, a queued
    experiment with one cell and its job, all inserted as the app in the org's context."""
    now = utc_now()
    run = Run(org_id, *(uuid.uuid4() for _ in range(7)), items=items)
    async with sessions() as s, s.begin():
        await s.execute(SET_ORG, {"v": str(org_id)})
        s.add(
            Project(
                id=run.project,
                org_id=org_id,
                name=f"P {run.project}",
                created_by=created_by,
                created_at=now,
            )
        )
        await s.flush()
        s.add(
            Dataset(
                id=run.dataset,
                org_id=org_id,
                project_id=run.project,
                name="D",
                row_count=items,
                columns=["q"],
                created_by=created_by,
                created_at=now,
            )
        )
        s.add(
            Prompt(id=run.prompt, org_id=org_id, project_id=run.project, name="Pr", created_at=now)
        )
        await s.flush()
        s.add_all(
            DatasetItem(org_id=org_id, dataset_id=run.dataset, idx=i, data={"q": f"q{i}"})
            for i in range(items)
        )
        s.add(
            PromptVersion(
                id=run.version,
                org_id=org_id,
                prompt_id=run.prompt,
                version=1,
                system="",
                user_template=user_template,
                variables=["q"],
                created_by=created_by,
                created_at=now,
            )
        )
        await s.flush()
        # Explicit columns without RETURNING for fixtures seeded on pre-0015 revisions.
        experiment = (
            insert(Experiment)
            .inline()
            .values(
                id=run.experiment,
                org_id=org_id,
                project_id=run.project,
                dataset_id=run.dataset,
                name="E",
                status="queued",
                created_by=created_by,
                created_at=now,
            )
        )
        if checks:
            await s.execute(
                text("select set_config('app.user_id', :v, true)"), {"v": str(created_by)}
            )
            experiment = experiment.values(
                check_count=len(checks),
                check_profile=dict(
                    version=1,
                    json_check_max_bytes=65536,
                    schema_max_bytes=16384,
                    schema_max_depth=10,
                ),
            )
        await s.execute(experiment)
        for i, spec in enumerate(checks, 1):
            await s.execute(
                text("""INSERT INTO experiment_checks
                (org_id,experiment_id,position,kind,expected_column,schema_text)
                VALUES(:org,:eid,:i,:kind,:col,:raw)"""),
                dict(
                    org=org_id,
                    eid=run.experiment,
                    i=i,
                    kind=spec["kind"],
                    col=spec.get("expected_column"),
                    raw=spec.get("schema_text"),
                ),
            )
        # Also seeds pre-finance revisions in migration tests. Name only revision 0009 columns.
        await s.execute(
            insert(ExperimentCell)
            .inline()
            .values(
                id=run.cell,
                org_id=org_id,
                experiment_id=run.experiment,
                prompt_version_id=run.version,
                provider="fake",
                model="fake",
                max_output_tokens=64,
                status="queued",
                created_at=now,
            )
        )
        await s.flush()
        # Core INSERT without RETURNING: the app has no SELECT on job_queue (ADR-0003).
        await s.execute(insert(Job).values(id=run.job, org_id=org_id, cell_id=run.cell))
    return run


async def add_results(worker_engine: AsyncEngine, run: Run, status: str = "pending") -> None:
    """Result rows for every item, inserted the way the worker does (its own role)."""
    async with worker_engine.begin() as conn:
        await conn.execute(SET_ORG, {"v": str(run.org_id)})
        await conn.execute(
            insert(Result),
            [
                {
                    "org_id": run.org_id,
                    "cell_id": run.cell,
                    "dataset_id": run.dataset,
                    "item_idx": i,
                    "status": status,
                }
                for i in range(run.items)
            ],
        )
