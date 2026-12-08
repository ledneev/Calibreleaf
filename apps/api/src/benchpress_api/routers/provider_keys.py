"""Provider-key endpoints with no checked-out DB connection during provider calls."""

import json
import re
import uuid
from collections.abc import Callable, Coroutine
from typing import Annotated, Any, cast

import anyio
from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from benchpress_api.auth import (
    CsrfProtectedSession,
    CurrentSession,
    RecentlyAuthenticatedSession,
    SessionFactoryDep,
    get_settings,
    has_valid_csrf,
)
from benchpress_api.db import DbSession, violated_constraint
from benchpress_api.errors import (
    BodyTimeout,
    CsrfInvalid,
    DomainError,
    InvalidProviderKey,
    NotAuthenticated,
    ProviderKeyAuthorizationChanged,
    ProviderKeyCheckFailed,
    ProviderKeyChecksBusy,
    ProviderKeyConflict,
    ProviderKeyReauthExpired,
    ProviderKeyRejected,
    ReauthenticationRequired,
    UnexpectedProviderRedirect,
)
from benchpress_api.http_errors import domain_error_handler
from benchpress_api.models.provider_key import Provider
from benchpress_api.org_access import AdminPrecheck, MemberContext, enter_checked
from benchpress_api.providers.groq import ProviderKeyChecker
from benchpress_api.repositories import organizations
from benchpress_api.request_body import read_body
from benchpress_api.security.in_flight import KeyedSlots
from benchpress_api.security.key_cipher import KeyCipher
from benchpress_api.services import provider_keys, sessions
from benchpress_api.services.provider_keys import (
    KeyIdentity,
    KeyTarget,
    ProviderKeyManagerView,
    ProviderKeyMemberView,
)
from benchpress_api.tenancy import OrgContext, Role, enter_user_context

KEY_MAX_LENGTH = 512
BODY_MAX_BYTES = 4096
BODY_DEADLINE = 5.0


class _ProviderKeyRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handle = super().get_route_handler()

        async def route(request: Request) -> Response:
            try:
                response = await handle(request)
            except DomainError as exc:
                response = await domain_error_handler(request, exc)
            except RequestValidationError:
                # Validation locations and context can also contain user-supplied values.
                response = await domain_error_handler(request, InvalidProviderKey())
            response.headers["Cache-Control"] = "no-store"
            return response

        return route


router = APIRouter(prefix="/api/orgs/{org_id}/provider-keys", route_class=_ProviderKeyRoute)


class ProviderKeyInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)

    api_key: SecretStr = Field(min_length=5, max_length=KEY_MAX_LENGTH)

    @field_validator("api_key")
    @classmethod
    def _bearer_characters(cls, key: SecretStr) -> SecretStr:
        if re.fullmatch(r"[A-Za-z0-9._~+/-]+=*", key.get_secret_value()) is None:
            raise ValueError("Invalid bearer token characters")
        return key


class CreateProviderKeyInput(ProviderKeyInput):
    provider: Provider


class _ErrorCode(BaseModel):
    code: str


class _KeyError(BaseModel):
    error: _ErrorCode


def _errors(codes: dict[int, str]) -> dict[int | str, dict[str, Any]]:
    return {
        status: {"model": _KeyError, "description": description}
        for status, description in codes.items()
    }


_READ_ERRORS = {401: "not_authenticated", 404: "not_found", 422: "invalid_provider_key"}
_WRITE_ERRORS = {
    **_READ_ERRORS,
    403: "csrf_invalid, forbidden, or reauthentication_required",
    409: "provider_key_conflict",
}
_SAVE_ERRORS = _errors(
    {
        **_WRITE_ERRORS,
        408: "body_timeout",
        409: (
            "provider_key_conflict, provider_key_authorization_changed,"
            " or provider_key_reauth_expired"
        ),
        413: "payload_too_large",
        422: "invalid_provider_key or provider_key_rejected",
        502: "provider_key_check_failed or unexpected_redirect",
        503: "provider_key_checks_busy",
    }
)


def _body_schema(model: type[ProviderKeyInput]) -> dict[str, Any]:
    return {
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": model.model_json_schema()}},
        }
    }


def _unique_fields(fields: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(fields)
    if len(result) != len(fields):
        raise ValueError("Duplicate JSON field")
    return result


def _reject_json_constant(_: str) -> object:
    raise ValueError("Invalid JSON constant")


async def _read_key(request: Request, model: type[ProviderKeyInput]) -> SecretStr:
    if (
        request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        != "application/json"
    ):
        raise InvalidProviderKey
    try:
        with anyio.fail_after(BODY_DEADLINE):
            body = await read_body(request, BODY_MAX_BYTES)
    except TimeoutError:
        pass
    else:
        try:
            return model.model_validate(
                json.loads(
                    body, object_pairs_hook=_unique_fields, parse_constant=_reject_json_constant
                )
            ).api_key
        except (ValueError, RecursionError):
            pass
        raise InvalidProviderKey
    raise BodyTimeout


async def _authorize(
    db: AsyncSession,
    request: Request,
    current: CurrentSession,
    org_id: uuid.UUID,
    target: KeyTarget,
    *,
    write: bool = False,
    dispatched: bool = False,
) -> tuple[OrgContext, KeyIdentity | None]:
    if not write:
        await db.execute(text("SET TRANSACTION READ ONLY"))
    if not has_valid_csrf(request, current.id):
        if dispatched:
            raise ProviderKeyAuthorizationChanged
        raise CsrfInvalid
    settings = get_settings(request)
    token = request.cookies.get(settings.session_cookie_name)
    if token is None:
        raise NotAuthenticated
    user = await enter_user_context(db, current.user.user_id)
    ctx = await enter_checked(db, user, org_id, Role.ADMIN)
    checked_at = None
    if write:
        # Membership changes take the same organization lock. Revocation can only precede
        # this transaction or wait until it finishes. Rotation locks only the key row.
        await organizations.lock(db, ctx)
        ctx = await enter_checked(db, user, org_id, Role.ADMIN)
        await sessions.lock_authenticated_session(db, current.id, user.user_id, token)

    conflict = False
    identity = None
    try:
        identity = await provider_keys.require_target(db, ctx, target, lock=write)
    except ProviderKeyConflict:
        conflict = True
    if write:
        # Transaction-start time is stale if a lock above blocked this writer.
        checked_at = (await db.execute(select(func.clock_timestamp()))).scalar_one()
    auth_remaining = await sessions.recheck_authentication(
        db, current.id, user.user_id, token, settings, checked_at=checked_at
    )
    if auth_remaining <= 0:
        if dispatched:
            raise ProviderKeyReauthExpired
        raise ReauthenticationRequired
    if conflict:
        raise ProviderKeyConflict
    return ctx, identity


async def _save(
    request: Request,
    current: CurrentSession,
    factory: SessionFactoryDep,
    org_id: uuid.UUID,
    target: KeyTarget,
    model: type[ProviderKeyInput],
) -> ProviderKeyManagerView:
    async with factory() as db, db.begin():
        await _authorize(db, request, current, org_id, target)
    key = await _read_key(request, model)
    async with factory() as db, db.begin():
        # A slow body can outlive the session or a manager's role.
        await _authorize(db, request, current, org_id, target)
    checker = cast(ProviderKeyChecker, request.app.state.provider_key_checker)
    slots = cast(KeyedSlots, request.app.state.provider_key_slots)
    with slots.hold(org_id.bytes):
        check = await checker.check_key(key)
    if check.outcome == "busy":
        raise ProviderKeyChecksBusy(1)
    cipher = cast(KeyCipher, request.app.state.key_cipher)
    try:
        async with factory() as db, db.begin():
            ctx, _ = await _authorize(
                db, request, current, org_id, target, write=True, dispatched=True
            )
            match check.outcome:
                case "rejected":
                    await provider_keys.event(db, ctx, target, "rejected", None)
                case "unexpected_redirect":
                    raise UnexpectedProviderRedirect
                case "failed":
                    raise ProviderKeyCheckFailed
                case _:
                    return await provider_keys.store_key(db, ctx, target, key, check, cipher)
    except IntegrityError as exc:
        if violated_constraint(exc) != "uq_provider_keys_org_id_provider":
            raise
    else:
        # Commit a rejected audit entry before the route maps this error to HTTP.
        raise ProviderKeyRejected
    raise ProviderKeyConflict


async def _recent_manager(
    _csrf: CsrfProtectedSession, _admin: AdminPrecheck, current: RecentlyAuthenticatedSession
) -> CurrentSession:
    """Check CSRF and membership before asking a manager to confirm their password."""
    return current


RecentManager = Annotated[CurrentSession, Depends(_recent_manager)]


@router.get("", responses=_errors(_READ_ERRORS))
async def list_provider_keys(
    ctx: MemberContext, db: DbSession
) -> list[ProviderKeyManagerView] | list[ProviderKeyMemberView]:
    return await provider_keys.list_views(db, ctx)


@router.post(
    "", status_code=201, responses=_SAVE_ERRORS, openapi_extra=_body_schema(CreateProviderKeyInput)
)
async def create_provider_key(
    org_id: uuid.UUID,
    request: Request,
    current: RecentManager,
    factory: SessionFactoryDep,
) -> ProviderKeyManagerView:
    return await _save(
        request, current, factory, org_id, KeyTarget("groq", uuid.uuid4()), CreateProviderKeyInput
    )


ExpectedRevision = Annotated[int, Query(ge=1, le=2**31 - 1)]


@router.put(
    "/{provider}/{key_id}", responses=_SAVE_ERRORS, openapi_extra=_body_schema(ProviderKeyInput)
)
async def replace_provider_key(
    org_id: uuid.UUID,
    provider: Provider,
    key_id: uuid.UUID,
    expected_revision: ExpectedRevision,
    request: Request,
    current: RecentManager,
    factory: SessionFactoryDep,
) -> ProviderKeyManagerView:
    return await _save(
        request,
        current,
        factory,
        org_id,
        KeyTarget(provider, key_id, expected_revision),
        ProviderKeyInput,
    )


@router.delete("/{provider}/{key_id}", status_code=204, responses=_errors(_WRITE_ERRORS))
async def delete_provider_key(
    org_id: uuid.UUID,
    provider: Provider,
    key_id: uuid.UUID,
    expected_revision: ExpectedRevision,
    request: Request,
    current: RecentManager,
    factory: SessionFactoryDep,
) -> None:
    target = KeyTarget(provider, key_id, expected_revision)
    async with factory() as db, db.begin():
        ctx, identity = await _authorize(db, request, current, org_id, target, write=True)
        assert identity is not None
        await provider_keys.delete_key(db, ctx, target, identity.kek_version)
