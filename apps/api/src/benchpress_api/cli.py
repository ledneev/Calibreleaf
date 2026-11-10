"""Server-side administration commands: `uv run benchpress <command>`.

`create-owner` creates an organization and its first owner (ADR-0004, "Первый
пользователь"). It connects as `benchpress_app`, under the same row-level security as
the API. The password is never taken from argv (shell history, `ps`): it is prompted
for, or read from stdin with `--password-stdin`.
"""

import argparse
import getpass
import sys
from collections.abc import Sequence
from typing import Annotated, TextIO

import anyio
from pydantic import AfterValidator, BaseModel, StringConstraints, ValidationError

from benchpress_api.db import assert_role_subject_to_rls, create_engine, create_session_factory
from benchpress_api.errors import EmailTaken, WeakPassword
from benchpress_api.repositories.users import normalize_email
from benchpress_api.security.passwords import PasswordHasher
from benchpress_api.services.owners import create_owner
from benchpress_api.settings import Settings, load_settings

EXIT_OK = 0
EXIT_ERROR = 1


def _check_email(value: str) -> str:
    value = normalize_email(value)
    local, at, domain = value.partition("@")
    if not (at and local and domain) or "@" in domain or any(c.isspace() for c in value):
        raise ValueError("not an e-mail address")
    return value


class CreateOwnerInput(BaseModel):
    email: Annotated[
        str, StringConstraints(min_length=3, max_length=320), AfterValidator(_check_email)
    ]
    org_name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="benchpress")
    commands = parser.add_subparsers(dest="command", required=True)
    owner = commands.add_parser("create-owner", help="create an organization and its first owner")
    owner.add_argument("--email", required=True)
    owner.add_argument("--org-name", required=True)
    owner.add_argument(
        "--password-stdin",
        action="store_true",
        help="read the password from the first line of stdin instead of prompting",
    )
    return parser


def _read_password(from_stdin: bool, stdin: TextIO) -> str | None:
    if from_stdin:
        # Only the line break is removed: spaces are part of the password.
        return stdin.readline().removesuffix("\n").removesuffix("\r")
    password = getpass.getpass("Password: ")
    if getpass.getpass("Repeat password: ") != password:
        return None
    return password


async def run(
    argv: Sequence[str] | None = None,
    *,
    settings: Settings | None = None,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    """The command itself; `main` is its synchronous entry point. Returns the exit code."""
    args = _parser().parse_args(argv)
    out, err = stdout or sys.stdout, stderr or sys.stderr
    try:
        data = CreateOwnerInput(email=args.email, org_name=args.org_name)
    except ValidationError as exc:
        fields = ", ".join(str(e["loc"][0]) for e in exc.errors())
        print(f"error: invalid {fields}", file=err)
        return EXIT_ERROR

    # Before the prompt: a misconfigured environment fails without asking for a password.
    app_settings = settings or load_settings()
    password = _read_password(args.password_stdin, stdin or sys.stdin)
    if password is None:
        print("error: passwords do not match", file=err)
        return EXIT_ERROR

    engine = create_engine(app_settings.database_url.get_secret_value(), pool_size=1)
    try:
        await assert_role_subject_to_rls(engine)
        created = await create_owner(
            create_session_factory(engine),
            PasswordHasher(app_settings),
            email=data.email,
            org_name=data.org_name,
            password=password,
        )
    except WeakPassword as exc:
        print(f"error: weak password ({exc.reason})", file=err)
        return EXIT_ERROR
    except EmailTaken:
        print("error: an account with this e-mail already exists; nothing was changed", file=err)
        return EXIT_ERROR
    finally:
        await engine.dispose()

    print(f"created organization {created.org_id} with owner {created.email}", file=out)
    return EXIT_OK


def main(argv: Sequence[str] | None = None) -> int:
    return anyio.run(lambda: run(argv))


if __name__ == "__main__":
    sys.exit(main())
