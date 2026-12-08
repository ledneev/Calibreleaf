"""Server-side administration commands: `uv run benchpress <command>`.

`create-owner` creates an organization and its first owner (ADR-0004, "Первый
пользователь"). It connects as `benchpress_app`, under the same row-level security as
the API. The password is never taken from argv (shell history, `ps`): it is prompted
for, or read from stdin with `--password-stdin`.

`serve` runs the API. It is the only supported way to start it, in prod too: it turns
off uvicorn's own proxy-header handling (ADR-0004, "IP клиента за reverse proxy").
"""

import argparse
import getpass
import sys
import uuid
import warnings
from collections.abc import Sequence
from typing import Any, NoReturn, TextIO

import anyio
import uvicorn
from pydantic import BaseModel, ValidationError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from benchpress_api.db import assert_role_subject_to_rls, create_engine, create_session_factory
from benchpress_api.errors import EmailTaken, NotFound, WeakPassword
from benchpress_api.providers.price_commands import prices_command
from benchpress_api.security.key_cipher import KeyConfigurationError, load_key_cipher
from benchpress_api.security.passwords import PasswordHasher
from benchpress_api.services.key_rotation import rewrap_keys
from benchpress_api.services.owners import create_owner
from benchpress_api.settings import Settings, load_settings
from benchpress_api.validation import DisplayName, Email

EXIT_OK = 0
EXIT_ERROR = 1

APP = "benchpress_api.main:create_app"


class CreateOwnerInput(BaseModel):
    email: Email
    org_name: DisplayName


class _Parser(argparse.ArgumentParser):
    """Never echoes argument values: an operator who typed the password on the command
    line must not also find it in captured stderr (deploy logs, CI)."""

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        self.exit(2, f"{self.prog}: error: invalid arguments, see {self.prog} --help\n")


def _parser() -> argparse.ArgumentParser:
    # No abbreviations: `--pass` must not silently mean `--password-stdin`.
    parser = _Parser(prog="benchpress", allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    owner = commands.add_parser(
        "create-owner", help="create an organization and its first owner", allow_abbrev=False
    )
    owner.add_argument("--email", required=True)
    owner.add_argument("--org-name", required=True)
    owner.add_argument(
        "--password-stdin",
        action="store_true",
        help="read the password from the first line of stdin instead of prompting",
    )
    rotation = commands.add_parser(
        "rewrap-keys", help="rewrap provider key DEKs for one organization", allow_abbrev=False
    )
    rotation.add_argument("--org-id", required=True, type=uuid.UUID)
    server = commands.add_parser("serve", help="run the API server", allow_abbrev=False)
    server.add_argument("--host", default="127.0.0.1")
    server.add_argument("--port", type=int, default=8000)
    server.add_argument("--reload", action="store_true", help="restart on code changes (dev)")
    prices = commands.add_parser("prices", help="inspect provider prices", allow_abbrev=False)
    actions = prices.add_subparsers(dest="prices_action", required=True)
    for action in ("pull", "check"):
        pricing = actions.add_parser(action, allow_abbrev=False)
        pricing.add_argument("provider", choices=["groq"])
        pricing.add_argument("--snapshot", help="path to a reviewed price snapshot")
    return parser


def uvicorn_options(*, host: str, port: int, reload: bool) -> dict[str, Any]:
    return {
        "app": APP,
        "factory": True,
        "host": host,
        "port": port,
        "reload": reload,
        # The app applies X-Forwarded-For itself, trusting only the proxies listed in
        # BENCHPRESS_FORWARDED_ALLOW_IPS ('*' rejected). uvicorn's own handling is on by
        # default and trusts FORWARDED_ALLOW_IPS from the environment, '*' included,
        # which would let any client forge its address past that validation.
        "proxy_headers": False,
    }


def serve(args: argparse.Namespace) -> int:
    uvicorn.run(**uvicorn_options(host=args.host, port=args.port, reload=args.reload))
    return EXIT_OK


class _PasswordInputError(Exception):
    pass


def _read_password(from_stdin: bool, stdin: TextIO) -> str:
    if from_stdin:
        if stdin.isatty():
            # Typed into a terminal, the password would be shown on screen.
            raise _PasswordInputError("--password-stdin needs piped input; omit it to be prompted")
        # Only the line break is removed: spaces are part of the password.
        return stdin.readline().removesuffix("\n").removesuffix("\r")
    with warnings.catch_warnings():
        # Without a terminal getpass falls back to echoing the input, with only a warning.
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            password = getpass.getpass("Password: ")
            repeated = getpass.getpass("Repeat password: ")
        except getpass.GetPassWarning:
            raise _PasswordInputError(
                "no terminal to prompt without echo; use --password-stdin"
            ) from None
    if repeated != password:
        raise _PasswordInputError("passwords do not match")
    return password


async def run(
    argv: Sequence[str] | None = None,
    *,
    settings: Settings | None = None,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    """Run an administrative command inside a running event loop."""
    args = _parser().parse_args(argv)
    if args.command == "rewrap-keys":
        return await _rewrap_keys(args, settings=settings, stdout=stdout, stderr=stderr)
    if args.command == "prices":
        return await prices_command(args, stdout=stdout, stderr=stderr)
    if args.command != "create-owner":
        raise ValueError(f"{args.command} cannot run inside an event loop; use main()")
    return await _create_owner(args, settings=settings, stdin=stdin, stdout=stdout, stderr=stderr)


async def _create_owner(
    args: argparse.Namespace,
    *,
    settings: Settings | None = None,
    stdin: TextIO | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    out, err = stdout or sys.stdout, stderr or sys.stderr
    try:
        data = CreateOwnerInput(email=args.email, org_name=args.org_name)
    except ValidationError as exc:
        fields = ", ".join(str(e["loc"][0]) for e in exc.errors())
        print(f"error: invalid {fields}", file=err)
        return EXIT_ERROR

    # Before the prompt: a misconfigured environment fails without asking for a password.
    app_settings = settings or load_settings()
    try:
        password = _read_password(args.password_stdin, stdin or sys.stdin)
    except _PasswordInputError as exc:
        print(f"error: {exc}", file=err)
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
    except SQLAlchemyError as exc:
        # The class name only: a full message may quote the offending value.
        print(f"error: database error ({type(exc).__name__}); nothing was changed", file=err)
        return EXIT_ERROR
    finally:
        await engine.dispose()

    print(f"created organization {created.org_id} with owner {created.email}", file=out)
    return EXIT_OK


async def _rewrap_keys(
    args: argparse.Namespace,
    *,
    settings: Settings | None = None,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
) -> int:
    out, err = stdout or sys.stdout, stderr or sys.stderr
    try:
        app_settings = settings or load_settings()
        cipher = load_key_cipher(app_settings.environment)
    except (ValidationError, KeyConfigurationError):
        print("error: invalid configuration for rewrap-keys", file=err)
        return EXIT_ERROR
    engine = create_engine(app_settings.database_url.get_secret_value(), pool_size=1)
    try:
        await assert_role_subject_to_rls(engine)
        async with engine.connect() as conn:
            if await conn.scalar(text("select current_user")) != "benchpress_app":
                raise RuntimeError("Unexpected database role")
        result = await rewrap_keys(create_session_factory(engine), args.org_id, cipher)
    except NotFound:
        print("error: organization not found", file=err)
        return EXIT_ERROR
    except (SQLAlchemyError, RuntimeError):
        print("error: rotation stopped, run again after resolving the database error", file=err)
        return EXIT_ERROR
    finally:
        await engine.dispose()

    print(
        f"org_id={args.org_id} target_version={cipher.current_version} scanned={result.scanned} "
        f"rewrapped={result.rewrapped} already_current={result.already_current} "
        f"remaining_non_current={result.remaining_non_current} unreadable={result.unreadable} "
        f"failed={result.failed}",
        file=out,
    )
    return (
        EXIT_ERROR
        if result.remaining_non_current or result.unreadable or result.failed
        else EXIT_OK
    )


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "serve":
        # uvicorn starts its own event loop.
        return serve(args)
    if args.command in ("rewrap-keys", "prices"):
        try:
            if args.command == "prices":
                return anyio.run(lambda: prices_command(args))
            return anyio.run(lambda: _rewrap_keys(args))
        except KeyboardInterrupt:
            return 130
    return anyio.run(lambda: _create_owner(args))


if __name__ == "__main__":
    sys.exit(main())
