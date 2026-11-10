"""Server-side administration commands: `uv run benchpress <command>`.

`create-owner` creates an organization and its first owner (ADR-0004, "Первый
пользователь"). It connects as `benchpress_app`, under the same row-level security as
the API. The password is never taken from argv (shell history, `ps`): it is prompted
for, or read from stdin with `--password-stdin`.
"""

import argparse
import getpass
import sys
import warnings
from collections.abc import Sequence
from typing import NoReturn, TextIO

import anyio
from pydantic import BaseModel, ValidationError
from sqlalchemy.exc import SQLAlchemyError

from benchpress_api.db import assert_role_subject_to_rls, create_engine, create_session_factory
from benchpress_api.errors import EmailTaken, WeakPassword
from benchpress_api.security.passwords import PasswordHasher
from benchpress_api.services.owners import create_owner
from benchpress_api.settings import Settings, load_settings
from benchpress_api.validation import DisplayName, Email

EXIT_OK = 0
EXIT_ERROR = 1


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
    return parser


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


def main(argv: Sequence[str] | None = None) -> int:
    return anyio.run(lambda: run(argv))


if __name__ == "__main__":
    sys.exit(main())
