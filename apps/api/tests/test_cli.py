"""`benchpress create-owner` (ADR-0004, "Первый пользователь"; decision R7)."""

import io
import logging
from pathlib import Path

import anyio
import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import benchpress_api
from benchpress_api import cli
from benchpress_api.models import User
from benchpress_api.settings import Settings

from world import login

pytestmark = pytest.mark.anyio

PASSWORD = "a long and uncommon passphrase"


async def create_owner(
    settings: Settings,
    email: str = "owner@example.com",
    org_name: str = "Acme",
    password: str = PASSWORD,
) -> tuple[int, str, str]:
    """Run the command with the password on stdin; returns (exit code, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    code = await cli.run(
        ["create-owner", "--email", email, "--org-name", org_name, "--password-stdin"],
        settings=settings,
        stdin=io.StringIO(password + "\n"),
        stdout=out,
        stderr=err,
    )
    return code, out.getvalue(), err.getvalue()


async def user_count(sessions: async_sessionmaker[AsyncSession]) -> int:
    async with sessions() as s:
        return await s.scalar(select(func.count()).select_from(User)) or 0


async def test_created_owner_can_log_in_and_owns_the_organization(
    settings: Settings, client: AsyncClient
) -> None:
    code, out, _ = await create_owner(settings, email=" Owner@Example.COM ", org_name=" Acme ")

    assert code == cli.EXIT_OK
    assert "owner@example.com" in out
    assert (await login(client, "owner@example.com", PASSWORD)).status_code == 200
    orgs = (await client.get("/api/orgs")).json()
    assert [(o["name"], o["role"]) for o in orgs] == [("Acme", "owner")]
    assert orgs[0]["id"] in out


async def test_existing_email_is_an_error_and_changes_nothing(
    settings: Settings, client: AsyncClient, app_sessions: async_sessionmaker[AsyncSession]
) -> None:
    assert (await create_owner(settings))[0] == cli.EXIT_OK

    code, out, err = await create_owner(
        settings, email="OWNER@example.com", org_name="Second", password="another long passphrase"
    )

    assert code == cli.EXIT_ERROR
    assert "already exists" in err
    assert out == ""
    assert await user_count(app_sessions) == 1
    # The old password still works and no second organization appeared.
    assert (await login(client, "owner@example.com", PASSWORD)).status_code == 200
    assert [o["name"] for o in (await client.get("/api/orgs")).json()] == ["Acme"]


async def test_concurrent_runs_for_one_email_create_one_account(
    settings: Settings, clean_db: None, app_sessions: async_sessionmaker[AsyncSession]
) -> None:
    # Both runs usually pass the early lookup; the unique constraint decides.
    codes: list[int] = []

    async def one(org_name: str) -> None:
        codes.append((await create_owner(settings, org_name=org_name))[0])

    async with anyio.create_task_group() as tg:
        tg.start_soon(one, "First")
        tg.start_soon(one, "Second")

    assert sorted(codes) == [cli.EXIT_OK, cli.EXIT_ERROR]
    assert await user_count(app_sessions) == 1


@pytest.mark.parametrize(
    ("password", "reason"),
    [("short", "too_short"), ("123456789012", "too_common"), ("x" * 129, "too_long")],
)
async def test_weak_password_is_rejected(
    settings: Settings,
    clean_db: None,
    app_sessions: async_sessionmaker[AsyncSession],
    password: str,
    reason: str,
) -> None:
    code, _, err = await create_owner(settings, password=password)

    assert code == cli.EXIT_ERROR
    assert reason in err
    assert await user_count(app_sessions) == 0


@pytest.mark.parametrize(
    ("email", "org_name", "field"),
    [("not-an-email", "Acme", "email"), ("a@b@c", "Acme", "email"), ("a@b.c", "   ", "org_name")],
)
async def test_invalid_input_is_rejected_before_any_change(
    settings: Settings,
    clean_db: None,
    app_sessions: async_sessionmaker[AsyncSession],
    email: str,
    org_name: str,
    field: str,
) -> None:
    code, _, err = await create_owner(settings, email=email, org_name=org_name)

    assert code == cli.EXIT_ERROR
    assert field in err
    assert await user_count(app_sessions) == 0


async def test_password_never_reaches_output_or_logs(
    settings: Settings, clean_db: None, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)

    _, out, err = await create_owner(settings)
    _, out2, err2 = await create_owner(settings, password="short")

    for text in (out, err, out2, err2, caplog.text):
        assert PASSWORD not in text
        assert "short" not in text.replace("too_short", "")


def test_password_cannot_be_passed_in_argv() -> None:
    with pytest.raises(SystemExit) as exc:
        cli.main(["create-owner", "--email", "a@b.c", "--org-name", "A", "--password", PASSWORD])
    assert exc.value.code == 2


async def test_prompted_passwords_must_match(
    settings: Settings,
    clean_db: None,
    app_sessions: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    answers = iter([PASSWORD, PASSWORD + "!"])
    monkeypatch.setattr("getpass.getpass", lambda _prompt="": next(answers))
    err = io.StringIO()

    code = await cli.run(
        ["create-owner", "--email", "a@b.c", "--org-name", "A"], settings=settings, stderr=err
    )

    assert code == cli.EXIT_ERROR
    assert "do not match" in err.getvalue()
    assert await user_count(app_sessions) == 0


def test_new_org_context_is_used_only_by_the_owner_service() -> None:
    # It sets app.org_id without a membership check; request code must never reach it.
    package = Path(benchpress_api.__file__).parent
    referencing = sorted(
        path.relative_to(package).as_posix()
        for path in package.rglob("*.py")
        if "enter_new_org_context" in path.read_text(encoding="utf-8")
    )
    assert referencing == ["services/owners.py", "tenancy.py"]
