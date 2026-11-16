import uuid
from datetime import datetime

from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from benchpress_api.auth import (
    CsrfProtectedSession,
    CurrentSessionDep,
    HasherDep,
    RateLimiterDep,
    RecentlyAuthenticatedSession,
    SessionFactoryDep,
    SettingsDep,
    clear_session_cookie,
    client_ip,
    new_csrf_token,
    set_session_cookie,
)
from benchpress_api.clock import utc_now
from benchpress_api.db import DbSession
from benchpress_api.errors import NotAuthenticated, NotFound
from benchpress_api.repositories import organizations, users
from benchpress_api.security.passwords import MAX_LENGTH
from benchpress_api.services import auth, sessions
from benchpress_api.settings import Settings
from benchpress_api.tenancy import Role, UserContext, enter_user_context

router = APIRouter(prefix="/api/auth", tags=["auth"])

_USER_AGENT_MAX = 512


class LoginRequest(BaseModel):
    # Lengths only: login must not reveal anything about the policy for new passwords.
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=MAX_LENGTH)


class UserOut(BaseModel):
    id: uuid.UUID
    email: str


class OrganizationOut(BaseModel):
    id: uuid.UUID
    name: str
    role: Role


class SessionOut(BaseModel):
    user: UserOut
    organizations: list[OrganizationOut]
    # A fresh token on every call; any token issued for this session stays valid.
    csrf_token: str
    reauthentication_remaining_seconds: int = Field(
        ge=0,
        description="Whole seconds left before sensitive actions need the password again, "
        "by database time; 0 means now. A hint for the web app: the server checks the same "
        "number and answers 403 reauthentication_required whatever the client computed.",
    )


# Answers with a CSRF token are never stored by the browser or a proxy.
NO_STORE = {"Cache-Control": "no-store"}


async def _session_out(
    db: AsyncSession,
    settings: Settings,
    session_id: uuid.UUID,
    user: UserContext,
    reauthentication_remaining_seconds: int,
) -> SessionOut:
    account = await users.get(db, user.user_id)
    if account is None:  # deleted between the session lookup and now
        raise NotAuthenticated
    orgs = await organizations.list_for_user(db, user)
    return SessionOut(
        user=UserOut(id=account.id, email=account.email),
        organizations=[OrganizationOut(id=o.id, name=o.name, role=o.role) for o in orgs],
        csrf_token=new_csrf_token(settings, session_id),
        reauthentication_remaining_seconds=reauthentication_remaining_seconds,
    )


async def start_session(
    db: AsyncSession,
    request: Request,
    response: Response,
    settings: Settings,
    user_id: uuid.UUID,
    *,
    ip: str | None,
) -> SessionOut:
    """Open a new session for a user who just proved who they are: set the cookie and
    return what the SPA needs. Used by login and by accepting an invitation."""
    user_agent = request.headers.get("user-agent")
    created = await sessions.create(
        db,
        user_id,
        now=utc_now(),
        settings=settings,
        user_agent=user_agent[:_USER_AGENT_MAX] if user_agent else None,
        ip=ip,
    )
    set_session_cookie(response, created.token, settings)
    response.headers.update(NO_STORE)
    user_ctx = await enter_user_context(db, user_id)
    remaining = await sessions.reauthentication_remaining_for(
        db, created.session.id, settings.reauthentication_window
    )
    return await _session_out(db, settings, created.session.id, user_ctx, remaining)


@router.post("/login")
async def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    db: DbSession,
    hasher: HasherDep,
    limiter: RateLimiterDep,
    factory: SessionFactoryDep,
    settings: SettingsDep,
) -> SessionOut:
    """Order of checks (ADR-0004), cheap to expensive: Fetch Metadata (middleware), body
    validation, rate limit (429, no hashing), password hash (503 if the queue is full),
    then the attempt is recorded. Every credential failure is the same 401.

    The request transaction (`db`) is first used only after the password check."""
    ip = client_ip(request)
    user = await auth.verify_password(
        factory,
        hasher,
        limiter,
        account=await auth.find_by_email(factory, body.email),
        key_email=body.email,
        password=body.password,
        ip=ip,
    )
    return await start_session(db, request, response, settings, user.id, ip=ip)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    current: CsrfProtectedSession, response: Response, db: DbSession, settings: SettingsDep
) -> None:
    await sessions.delete_session(db, current.id)
    clear_session_cookie(response, settings)


@router.get("/session")
async def get_session(
    current: CurrentSessionDep, db: DbSession, settings: SettingsDep, response: Response
) -> SessionOut:
    response.headers.update(NO_STORE)
    return await _session_out(
        db, settings, current.id, current.user, current.reauthentication_remaining_seconds
    )


class PasswordRequest(BaseModel):
    password: str = Field(min_length=1, max_length=MAX_LENGTH)


@router.post("/reauthenticate", status_code=status.HTTP_204_NO_CONTENT)
async def reauthenticate(
    body: PasswordRequest,
    request: Request,
    current: CsrfProtectedSession,
    db: DbSession,
    hasher: HasherDep,
    limiter: RateLimiterDep,
    factory: SessionFactoryDep,
) -> None:
    """Confirm the password of the signed-in user, opening the 15-minute window for
    sensitive actions. Same rate limit, hashing queue and CSRF checks as login."""
    account = await auth.find_by_id(factory, current.user.user_id)
    if account is None:
        raise NotAuthenticated
    await auth.verify_password(
        factory,
        hasher,
        limiter,
        account=account,
        key_email=account.email,
        password=body.password,
        ip=client_ip(request),
    )
    await sessions.mark_reauthenticated(db, current.id)


class ChangePasswordRequest(BaseModel):
    # Length is checked by the password policy, which reports a reason.
    new_password: str = Field(max_length=MAX_LENGTH * 4)


@router.post("/password", status_code=status.HTTP_204_NO_CONTENT)
async def change_password(
    body: ChangePasswordRequest,
    current: RecentlyAuthenticatedSession,
    db: DbSession,
    hasher: HasherDep,
) -> None:
    """Needs recent re-authentication; revokes every other session of the user."""
    await auth.change_password(
        db,
        hasher,
        user_id=current.user.user_id,
        new_password=body.new_password,
        current_session_id=current.id,
    )


class SessionInfo(BaseModel):
    id: uuid.UUID
    created_at: datetime
    last_seen_at: datetime
    user_agent: str | None
    ip: str | None
    current: bool


@router.get("/sessions")
async def list_sessions(
    current: CurrentSessionDep, db: DbSession, settings: SettingsDep
) -> list[SessionInfo]:
    rows = await sessions.list_live(db, current.user.user_id, now=utc_now(), settings=settings)
    return [
        SessionInfo(
            id=r.id,
            created_at=r.created_at,
            last_seen_at=r.last_seen_at,
            user_agent=r.user_agent,
            ip=str(r.ip) if r.ip is not None else None,
            current=r.id == current.id,
        )
        for r in rows
    ]


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_session(
    session_id: uuid.UUID,
    current: CsrfProtectedSession,
    response: Response,
    db: DbSession,
    settings: SettingsDep,
) -> None:
    """Revoke one of the user's own sessions; someone else's session is a 404."""
    revoked = await sessions.revoke(
        db, user_id=current.user.user_id, session_id=session_id, now=utc_now()
    )
    if not revoked:
        raise NotFound
    if session_id == current.id:
        clear_session_cookie(response, settings)


@router.delete("/sessions", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_other_sessions(current: CsrfProtectedSession, db: DbSession) -> None:
    """Sign out everywhere else; the current session stays."""
    await sessions.revoke_all(db, user_id=current.user.user_id, now=utc_now(), keep=current.id)
