"""The re-authentication window by database time (step e1).

The stamp is written by the database and the check reads the seconds left from the same
SELECT that resolves the session, so the API process clock cannot shift the window. A
rejected sensitive request writes nothing: that is what makes the web app's automatic
retry after `reauthentication_required` or `csrf_invalid` safe.
"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, cast

import pytest
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute, iter_route_contexts
from httpx import AsyncClient, Response
from sqlalchemy import DateTime, func, literal, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from benchpress_api.auth import require_recent_authentication
from benchpress_api.clock import utc_now
from benchpress_api.main import create_app
from benchpress_api.models import Dataset, Invitation, Membership, User, UserSession
from benchpress_api.security.csrf import SAFE_METHODS
from benchpress_api.services import sessions
from benchpress_api.settings import Settings

from world import PASSWORD, World, invitations_url, invite, sign_in, token_of

pytestmark = pytest.mark.anyio

Sessions = async_sessionmaker[AsyncSession]
# argon2 runs before the stamp is written; a slow CI machine must not fail the test.
TOLERANCE = timedelta(seconds=3)
NEW_PASSWORD = "a much better passphrase 42"


async def _stamp_age(db: Sessions) -> timedelta:
    """How long ago, by database time, the only session's password was entered."""
    async with db() as s:
        return (await s.execute(select(func.now() - UserSession.reauthenticated_at))).scalar_one()


async def _set_stamp(db: Sessions, age: timedelta) -> None:
    async with db() as s, s.begin():
        await s.execute(update(UserSession).values(reauthenticated_at=func.now() - age))


async def test_the_stamp_is_database_time_whatever_the_process_clock_says(
    alice: World, client: AsyncClient, app_sessions: Sessions, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The API process clock is an hour ahead of the database, for both sources of process
    # time: the one sessions are written with (routers.auth) and the one they are resolved
    # with (auth). A stamp written by, or a check made with, that clock would find the
    # window over an hour ago; session expiry still works, it uses the same skewed clock.
    skewed = utc_now() + timedelta(hours=1)
    monkeypatch.setattr("benchpress_api.routers.auth.utc_now", lambda: skewed)
    monkeypatch.setattr("benchpress_api.auth.utc_now", lambda: skewed)

    headers = await sign_in(client, "alice@example.com")
    assert abs(await _stamp_age(app_sessions)) <= TOLERANCE

    await _set_stamp(app_sessions, timedelta(hours=2))
    reauth = await client.post(
        "/api/auth/reauthenticate", json={"password": PASSWORD}, headers=headers
    )
    assert reauth.status_code == 204
    assert abs(await _stamp_age(app_sessions)) <= TOLERANCE

    change = await client.post(
        "/api/auth/password", json={"new_password": NEW_PASSWORD}, headers=headers
    )
    assert change.status_code == 204


async def test_remaining_seconds_by_database_time(
    alice: World, client: AsyncClient, app_sessions: Sessions, settings: Settings
) -> None:
    await sign_in(client, "alice@example.com")
    token = client.cookies[settings.session_cookie_name]
    window = int(settings.reauthentication_window.total_seconds())

    async def remaining() -> int:
        async with app_sessions() as s, s.begin():
            found = await sessions.resolve(s, token, now=utc_now(), settings=settings)
            assert found is not None
            return found.reauthentication_remaining_seconds

    assert window - TOLERANCE.total_seconds() <= await remaining() <= window
    await _set_stamp(app_sessions, timedelta(minutes=5))
    assert window - 300 - TOLERANCE.total_seconds() <= await remaining() <= window - 300
    await _set_stamp(app_sessions, timedelta(days=1))
    assert await remaining() == 0  # never negative


async def test_a_null_stamp_means_no_time_left(app_sessions: Sessions, settings: Settings) -> None:
    expression = sessions.reauthentication_remaining(
        literal(None, DateTime(timezone=True)), settings.reauthentication_window
    )
    async with app_sessions() as s:
        assert (await s.execute(select(expression))).scalar_one() == 0


async def test_the_stamp_column_refuses_null(
    alice: World, client: AsyncClient, app_sessions: Sessions
) -> None:
    await sign_in(client, "alice@example.com")
    with pytest.raises(IntegrityError, match="not-null"):
        async with app_sessions() as s, s.begin():
            await s.execute(update(UserSession).values(reauthenticated_at=None))


# Every route behind RecentlyAuthenticatedSession, with a request that succeeds when the
# window is open. Deny by default: every unsafe route is either here or in NOT_SENSITIVE
# with a reason, so a new one (e.g. provider API keys, sensitive per ADR-0004) fails
# test_every_unsafe_route_is_classified until someone decides.
@dataclass(frozen=True)
class _Sensitive:
    method: str
    path: Callable[[World], str]
    body: dict[str, Any] | None
    ok_status: int


SENSITIVE = {
    "set_budget": _Sensitive(
        "PUT",
        lambda w: f"/api/orgs/{w.org_a}/budget",
        {"operation_id": "f7298372-ced9-446f-a0de-676d7ecc943b", "amount_usd": "1"},
        200,
    ),
    "change_password": _Sensitive(
        "POST", lambda w: "/api/auth/password", {"new_password": NEW_PASSWORD}, 204
    ),
    "create_invitation": _Sensitive(
        "POST",
        lambda w: invitations_url(w.org_a),
        {"email": "x@example.com"},
        201,
    ),
    "change_member_role": _Sensitive(
        "PATCH", lambda w: f"/api/orgs/{w.org_a}/members/{w.carol}", {"role": "admin"}, 204
    ),
    "remove_member": _Sensitive(
        "DELETE", lambda w: f"/api/orgs/{w.org_a}/members/{w.carol}", None, 204
    ),
}


# The provider-key suite checks the same window with its own PostgreSQL fixtures and
# mock transport. Keep these routes in the deny-by-default classification as well.
BYOK_SENSITIVE = {"create_provider_key", "replace_provider_key", "delete_provider_key"}


def _calls(dependant: Dependant) -> Iterator[Callable[..., Any]]:
    for sub in dependant.dependencies:
        if sub.call is not None:
            yield sub.call
        yield from _calls(sub)


# Unsafe routes that do not need a recent password entry, each with its reason.
NOT_SENSITIVE = {
    "login": "enters the password itself",
    "reauthenticate": "enters the password itself; opens the window",
    "preview_invitation": "no session; READ ONLY",
    "accept_invitation_new_account": "no session; the invitee sets the password",
    "accept_invitation": "joins with the invited role; grants the caller nothing over others",
    "logout": "ends the caller's own session",
    "revoke_session": "ends one of the caller's own sessions: protective",
    "revoke_other_sessions": "ends the caller's other sessions: protective",
    "revoke_invitation": "takes access away, grants none (ADR-0004 lists creation only)",
    "leave_organization": "removes only the caller",
    "create_project": "ordinary work inside the organization",
    "update_project": "ordinary work inside the organization",
    "delete_project": "ordinary work; typed confirmation in the UI (step e7)",
    "upload_dataset": "ordinary work inside the organization",
    "delete_dataset": "ordinary work; the author or an admin (R13)",
    "append_prompt_version": "prompt author or manager saves an immutable version",
    "create_prompt": "ordinary work inside the organization",
    "create_experiment": "member uses the approved organization budget",
    "delete_experiment": "author or manager removes a closed experiment",
    "estimate_experiment": "read-only estimate",
    "cancel_experiment": "stops work: protective; the author or an admin",
}


def _routes() -> list[Any]:
    routes = [
        ctx
        for ctx in iter_route_contexts(create_app(Settings(environment="dev")).routes)
        if isinstance(ctx.original_route, APIRoute)
    ]
    assert len(routes) > 20  # the whole table, not an empty or partial list
    return routes


def test_every_unsafe_route_is_classified() -> None:
    unsafe = {cast(str, c.name) for c in _routes() if set(c.methods or ()) - SAFE_METHODS}
    assert not set(SENSITIVE) & BYOK_SENSITIVE
    sensitive = set(SENSITIVE) | BYOK_SENSITIVE
    assert not sensitive & set(NOT_SENSITIVE)
    assert all(reason.strip() for reason in NOT_SENSITIVE.values())
    unclassified = unsafe - sensitive - set(NOT_SENSITIVE)
    assert not unclassified, (
        f"Add to SENSITIVE (and the dependency) or NOT_SENSITIVE: {unclassified}"
    )
    assert sensitive | set(NOT_SENSITIVE) <= unsafe  # no stale names


def test_every_sensitive_route_has_the_dependency() -> None:
    sensitive = {
        cast(str, ctx.name)
        for ctx in _routes()
        if require_recent_authentication in set(_calls(cast(Dependant, ctx.dependant)))
    }
    assert sensitive == set(SENSITIVE) | BYOK_SENSITIVE


async def _snapshot(db: Sessions, world: World) -> tuple[object, ...]:
    """Everything a sensitive route or an upload could write, read under org A."""
    async with db() as s, s.begin():
        await s.execute(text("select set_config('app.org_id', :v, true)"), {"v": str(world.org_a)})
        password_hash = await s.scalar(select(User.password_hash).where(User.id == world.alice))
        members = (
            await s.execute(
                select(Membership.user_id, Membership.role)
                .where(Membership.org_id == world.org_a)
                .order_by(Membership.user_id)
            )
        ).all()
        invitations = await s.scalar(select(func.count()).select_from(Invitation))
        datasets = await s.scalar(select(func.count()).select_from(Dataset))
        live_sessions = await s.scalar(
            select(func.count()).select_from(UserSession).where(UserSession.revoked_at.is_(None))
        )
    return password_hash, tuple(members), invitations, datasets, live_sessions


async def _send(
    client: AsyncClient, world: World, route: _Sensitive, headers: dict[str, str]
) -> Response:
    return await client.request(route.method, route.path(world), json=route.body, headers=headers)


@pytest.mark.parametrize("name", sorted(SENSITIVE))
@pytest.mark.parametrize(
    ("age", "allowed"),
    [
        (timedelta(), True),  # the password was just entered: the whole window
        (timedelta(minutes=15) - timedelta(seconds=30), True),
        (timedelta(minutes=15) - timedelta(milliseconds=500), False),  # rounds down to 0
        (timedelta(minutes=15), False),
        (timedelta(days=1), False),
    ],
)
async def test_sensitive_routes_check_the_window_and_write_nothing_when_refused(
    everyone: World,
    client: AsyncClient,
    app_sessions: Sessions,
    name: str,
    age: timedelta,
    allowed: bool,
) -> None:
    route = SENSITIVE[name]
    headers = await sign_in(client, "alice@example.com")
    await _set_stamp(app_sessions, age)
    before = await _snapshot(app_sessions, everyone)

    hint = (await client.get("/api/auth/session")).json()["reauthentication_remaining_seconds"]
    response = await _send(client, everyone, route, headers)

    assert (hint > 0) == allowed  # what the web app is told is what the server checks
    if allowed:
        assert response.status_code == route.ok_status, response.text
    else:
        assert response.status_code == 403
        assert response.json() == {"error": {"code": "reauthentication_required"}}
        assert await _snapshot(app_sessions, everyone) == before


@pytest.mark.parametrize("name", [*sorted(SENSITIVE), "upload_dataset"])
async def test_a_missing_csrf_token_is_refused_before_anything_is_written(
    everyone: World, client: AsyncClient, app_sessions: Sessions, name: str
) -> None:
    if name == "upload_dataset":
        headers = await sign_in(client, "alice@example.com")
        projects = f"/api/orgs/{everyone.org_a}/projects"
        project = await client.post(projects, json={"name": "P"}, headers=headers)
        assert project.status_code == 201
        before = await _snapshot(app_sessions, everyone)
        response = await client.post(
            f"{projects}/{project.json()['id']}/datasets",
            json={"name": "Golden set", "items": [{"q": "2+2", "a": "4"}]},
        )
    else:
        await sign_in(client, "alice@example.com")
        before = await _snapshot(app_sessions, everyone)
        response = await _send(client, everyone, SENSITIVE[name], {})

    assert response.status_code == 403
    assert response.json() == {"error": {"code": "csrf_invalid"}}
    assert await _snapshot(app_sessions, everyone) == before


def _window(settings: Settings) -> int:
    return int(settings.reauthentication_window.total_seconds())


def _about(seconds: int) -> range:
    return range(seconds - int(TOLERANCE.total_seconds()), seconds + 1)


async def _remaining(client: AsyncClient) -> int:
    response = await client.get("/api/auth/session")
    assert response.status_code == 200
    return response.json()["reauthentication_remaining_seconds"]


async def test_every_session_answer_reports_the_time_left(
    everyone: World, client: AsyncClient, other_client: AsyncClient, settings: Settings
) -> None:
    window = _window(settings)
    login = await client.post(
        "/api/auth/login", json={"email": "alice@example.com", "password": PASSWORD}
    )
    assert login.json()["reauthentication_remaining_seconds"] in _about(window)
    assert login.headers["cache-control"] == "no-store"
    session = await client.get("/api/auth/session")
    assert session.json()["reauthentication_remaining_seconds"] in _about(window)
    assert session.headers["cache-control"] == "no-store"

    headers = {"X-CSRF-Token": login.json()["csrf_token"]}
    link = (await invite(client, everyone, headers, "new@example.com"))["link"]
    accepted = await other_client.post(
        "/api/invitations/accept-new",
        json={"token": token_of(link), "email": "new@example.com", "password": NEW_PASSWORD},
    )
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["reauthentication_remaining_seconds"] in _about(window)
    assert accepted.headers["cache-control"] == "no-store"


async def test_time_left_goes_down_and_reauthenticate_restores_it(
    alice: World, client: AsyncClient, app_sessions: Sessions, settings: Settings
) -> None:
    window = _window(settings)
    headers = await sign_in(client, "alice@example.com")

    await _set_stamp(app_sessions, timedelta(minutes=5))
    assert await _remaining(client) in _about(window - 300)
    await _set_stamp(app_sessions, timedelta(days=1))
    assert await _remaining(client) == 0

    # reauthenticate answers 204, so the web app asks for the session again afterwards.
    reauth = await client.post(
        "/api/auth/reauthenticate", json={"password": PASSWORD}, headers=headers
    )
    assert reauth.status_code == 204
    assert await _remaining(client) in _about(window)


async def test_a_stamp_far_in_the_future_proves_nothing(
    alice: World, client: AsyncClient, app_sessions: Sessions
) -> None:
    # A database clock stepped back an hour: while the stamp is more than the tolerance
    # ahead, nothing is allowed. The window does not stay open the whole time, but its end
    # still moves by the step (accepted risk, ADR-0004).
    headers = await sign_in(client, "alice@example.com")
    await _set_stamp(app_sessions, -timedelta(hours=1))

    assert await _remaining(client) == 0
    refused = await client.post(
        "/api/auth/password", json={"new_password": NEW_PASSWORD}, headers=headers
    )
    assert refused.status_code == 403
    assert refused.json() == {"error": {"code": "reauthentication_required"}}


async def test_a_stamp_slightly_in_the_future_shows_at_most_the_window(
    alice: World, client: AsyncClient, app_sessions: Sessions, settings: Settings
) -> None:
    # Within the tolerance, e.g. accept-new answering from a transaction that waited on
    # locks before it inserted the session: trusted, but never more than the window.
    headers = await sign_in(client, "alice@example.com")
    await _set_stamp(app_sessions, -sessions.STAMP_FUTURE_TOLERANCE / 2)

    # _about allows a slow machine; losing the cap (window + 5) still fails.
    assert await _remaining(client) in _about(_window(settings))
    allowed = await client.post(
        "/api/auth/password", json={"new_password": NEW_PASSWORD}, headers=headers
    )
    assert allowed.status_code == 204
