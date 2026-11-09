from datetime import timedelta
from typing import cast

import pytest
from fastapi import FastAPI
from httpx import AsyncClient, Response
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from benchpress_api.clock import utc_now
from benchpress_api.models import UserSession
from benchpress_api.security.passwords import PasswordHasher

from world import PASSWORD, World, login, set_password_hash, sign_in

pytestmark = pytest.mark.anyio

Sessions = async_sessionmaker[AsyncSession]
NEW_PASSWORD = "a much better passphrase 42"


async def _age_reauthentication(db: Sessions, minutes: int = 16) -> None:
    async with db() as s, s.begin():
        await s.execute(
            update(UserSession).values(reauthenticated_at=utc_now() - timedelta(minutes=minutes))
        )


async def _change(
    client: AsyncClient, headers: dict[str, str], password: str = NEW_PASSWORD
) -> Response:
    return await client.post("/api/auth/password", json={"new_password": password}, headers=headers)


async def test_login_counts_as_fresh_authentication(alice: World, client: AsyncClient) -> None:
    headers = await sign_in(client, "alice@example.com")
    assert (await _change(client, headers)).status_code == 204


async def test_sensitive_action_needs_recent_password_entry(
    alice: World, client: AsyncClient, app_sessions: Sessions
) -> None:
    headers = await sign_in(client, "alice@example.com")
    await _age_reauthentication(app_sessions)

    stale = await _change(client, headers)
    assert stale.status_code == 403
    assert stale.json() == {"error": {"code": "reauthentication_required"}}

    wrong = await client.post(
        "/api/auth/reauthenticate", json={"password": "not the password at all"}, headers=headers
    )
    assert wrong.status_code == 401
    assert wrong.json() == {"error": {"code": "invalid_credentials"}}

    ok = await client.post("/api/auth/reauthenticate", json={"password": PASSWORD}, headers=headers)
    assert ok.status_code == 204
    assert (await _change(client, headers)).status_code == 204


async def test_reauthenticate_has_csrf_and_rate_limit(
    alice: World, client: AsyncClient, verify_calls: list[str]
) -> None:
    headers = await sign_in(client, "alice@example.com")

    no_token = await client.post("/api/auth/reauthenticate", json={"password": PASSWORD})
    assert no_token.status_code == 403
    assert no_token.json() == {"error": {"code": "csrf_invalid"}}

    for _ in range(5):
        await client.post("/api/auth/reauthenticate", json={"password": "x" * 12}, headers=headers)
    verify_calls.clear()
    limited = await client.post(
        "/api/auth/reauthenticate", json={"password": PASSWORD}, headers=headers
    )
    assert limited.status_code == 429
    assert verify_calls == []


async def test_password_change_revokes_other_sessions_and_swaps_credentials(
    alice: World, client: AsyncClient, other_client: AsyncClient
) -> None:
    headers = await sign_in(client, "alice@example.com")
    await sign_in(other_client, "alice@example.com")

    assert (await _change(client, headers)).status_code == 204

    assert (await client.get("/api/auth/session")).status_code == 200
    assert (await other_client.get("/api/auth/session")).status_code == 401
    assert (await login(other_client, "alice@example.com")).status_code == 401
    assert (await login(other_client, "alice@example.com", NEW_PASSWORD)).status_code == 200


async def test_new_password_must_pass_the_policy(alice: World, client: AsyncClient) -> None:
    headers = await sign_in(client, "alice@example.com")

    weak = await _change(client, headers, "1q2w3e4r5t6y")

    assert weak.status_code == 422
    assert weak.json() == {"error": {"code": "weak_password", "reason": "too_common"}}
    assert (await login(client, "alice@example.com")).status_code == 200  # unchanged


async def test_list_and_revoke_sessions(
    alice: World, client: AsyncClient, other_client: AsyncClient
) -> None:
    headers = await sign_in(client, "alice@example.com")
    await sign_in(other_client, "alice@example.com")

    listed = (await client.get("/api/auth/sessions")).json()
    assert len(listed) == 2
    assert [s["current"] for s in listed].count(True) == 1
    other_id = next(s["id"] for s in listed if not s["current"])
    assert listed[0]["ip"] == "127.0.0.1"

    no_token = await client.delete(f"/api/auth/sessions/{other_id}")
    assert no_token.status_code == 403
    assert (
        await client.delete(f"/api/auth/sessions/{other_id}", headers=headers)
    ).status_code == 204
    assert (await other_client.get("/api/auth/session")).status_code == 401
    # Already revoked, so nothing live with that id any more.
    again = await client.delete(f"/api/auth/sessions/{other_id}", headers=headers)
    assert again.status_code == 404


async def test_cannot_revoke_someone_elses_session(
    app: FastAPI,
    alice: World,
    client: AsyncClient,
    other_client: AsyncClient,
    app_sessions: Sessions,
) -> None:
    hasher = cast(PasswordHasher, app.state.password_hasher)
    await set_password_hash(app_sessions, alice.bob, await hasher.hash(PASSWORD))
    headers = await sign_in(client, "alice@example.com")
    await sign_in(other_client, "bob@example.com")
    bob_session = (await other_client.get("/api/auth/sessions")).json()[0]["id"]

    response = await client.delete(f"/api/auth/sessions/{bob_session}", headers=headers)

    assert response.status_code == 404
    assert (await other_client.get("/api/auth/session")).status_code == 200


async def test_revoke_all_others_and_revoke_current(
    alice: World, client: AsyncClient, other_client: AsyncClient
) -> None:
    headers = await sign_in(client, "alice@example.com")
    await sign_in(other_client, "alice@example.com")

    assert (await client.delete("/api/auth/sessions", headers=headers)).status_code == 204
    assert (await other_client.get("/api/auth/session")).status_code == 401
    current = (await client.get("/api/auth/sessions")).json()
    assert [s["current"] for s in current] == [True]

    response = await client.delete(f"/api/auth/sessions/{current[0]['id']}", headers=headers)
    assert response.status_code == 204
    assert "max-age=0" in response.headers["set-cookie"].lower()
    assert (await client.get("/api/auth/session")).status_code == 401
