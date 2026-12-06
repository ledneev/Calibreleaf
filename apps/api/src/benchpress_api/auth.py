"""HTTP side of authentication: the session cookie and the current-session dependency."""

import uuid
from dataclasses import dataclass
from typing import Annotated, cast

from fastapi import Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from benchpress_api.clock import utc_now
from benchpress_api.db import DbSession
from benchpress_api.errors import CsrfInvalid, NotAuthenticated, ReauthenticationRequired
from benchpress_api.run_settings import RunSettings
from benchpress_api.security.csrf import issue_token, verify_token
from benchpress_api.security.in_flight import InFlight
from benchpress_api.security.passwords import PasswordHasher
from benchpress_api.security.rate_limit import RateLimiter
from benchpress_api.services import sessions
from benchpress_api.settings import Settings
from benchpress_api.tenancy import UserContext, enter_user_context


def get_settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


def get_run_settings(request: Request) -> RunSettings:
    return cast(RunSettings, request.app.state.run_settings)


def get_password_hasher(request: Request) -> PasswordHasher:
    return cast(PasswordHasher, request.app.state.password_hasher)


def get_invitation_hashing(request: Request) -> InFlight:
    return cast(InFlight, request.app.state.invitation_hashing)


def get_rate_limiter(request: Request) -> RateLimiter:
    return cast(RateLimiter, request.app.state.rate_limiter)


def get_session_factory(request: Request) -> async_sessionmaker[AsyncSession]:
    """For short auxiliary transactions; never use while the request transaction is open
    on a connection (see db.get_session)."""
    return cast(async_sessionmaker[AsyncSession], request.app.state.session_factory)


def client_ip(request: Request) -> str | None:
    """The client address, already resolved through trusted proxies by the middleware."""
    return request.client.host if request.client else None


SettingsDep = Annotated[Settings, Depends(get_settings)]
RunSettingsDep = Annotated[RunSettings, Depends(get_run_settings)]
HasherDep = Annotated[PasswordHasher, Depends(get_password_hasher)]
RateLimiterDep = Annotated[RateLimiter, Depends(get_rate_limiter)]
InvitationHashingDep = Annotated[InFlight, Depends(get_invitation_hashing)]
SessionFactoryDep = Annotated[async_sessionmaker[AsyncSession], Depends(get_session_factory)]


@dataclass(frozen=True, slots=True)
class CurrentSession:
    id: uuid.UUID
    # Whole seconds left in the re-authentication window, by database time; 0 = needed now.
    reauthentication_remaining_seconds: int
    user: UserContext


async def current_session(request: Request, db: DbSession) -> CurrentSession:
    """Resolve the session cookie and set `app.user_id` in the request transaction.

    The lookup and the occasional last_seen_at update run in their own short
    transaction, so the request transaction stays free of writes it did not ask for.
    It runs before the request transaction takes a connection; `app.user_id` is then
    applied when it does (db.get_session), so one request holds one connection at most.
    """
    settings = get_settings(request)
    token = request.cookies.get(settings.session_cookie_name)
    if not token:
        raise NotAuthenticated
    async with get_session_factory(request)() as s, s.begin():
        found = await sessions.resolve(s, token, now=utc_now(), settings=settings)
        if found is None:
            raise NotAuthenticated
        session_id, user_id = found.session.id, found.session.user_id
    user = await enter_user_context(db, user_id)
    return CurrentSession(
        id=session_id,
        reauthentication_remaining_seconds=found.reauthentication_remaining_seconds,
        user=user,
    )


CurrentSessionDep = Annotated[CurrentSession, Depends(current_session)]

CSRF_HEADER = "X-CSRF-Token"


def has_valid_csrf(request: Request, session_id: uuid.UUID) -> bool:
    token = request.headers.get(CSRF_HEADER)
    return bool(
        token and verify_token(token, session_id, get_settings(request).csrf_accepted_secrets)
    )


async def require_csrf_token(request: Request, current: CurrentSessionDep) -> CurrentSession:
    """The current session, after checking the session-bound CSRF token header."""
    if not has_valid_csrf(request, current.id):
        raise CsrfInvalid
    return current


# Every authenticated state-changing route takes this instead of CurrentSessionDep.
CsrfProtectedSession = Annotated[CurrentSession, Depends(require_csrf_token)]


async def require_recent_authentication(current: CsrfProtectedSession) -> CurrentSession:
    """For sensitive actions: the password was entered in this session within the window
    (15 minutes), by database time. The same number the session answer reports, so the
    web app's hint and this check cannot disagree because of the API process clock."""
    if current.reauthentication_remaining_seconds <= 0:
        raise ReauthenticationRequired
    return current


RecentlyAuthenticatedSession = Annotated[CurrentSession, Depends(require_recent_authentication)]


def new_csrf_token(settings: Settings, session_id: uuid.UUID) -> str:
    return issue_token(settings.csrf_secret.get_secret_value().encode(), session_id)


def set_session_cookie(response: Response, token: str, settings: Settings) -> None:
    response.set_cookie(
        settings.session_cookie_name,
        token,
        max_age=int(settings.session_absolute_timeout.total_seconds()),
        path="/",
        secure=settings.session_cookie_secure,
        httponly=True,
        samesite="strict",
    )


def clear_session_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        settings.session_cookie_name,
        path="/",
        secure=settings.session_cookie_secure,
        httponly=True,
        samesite="strict",
    )
