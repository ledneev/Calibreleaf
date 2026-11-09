import uuid

from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from benchpress_api.auth import (
    CsrfProtectedSession,
    CurrentSessionDep,
    HasherDep,
    RateLimiterDep,
    SettingsDep,
    clear_session_cookie,
    client_ip,
    new_csrf_token,
    set_session_cookie,
)
from benchpress_api.clock import utc_now
from benchpress_api.db import DbSession
from benchpress_api.errors import InvalidCredentials, NotAuthenticated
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


async def _session_out(
    db: AsyncSession, settings: Settings, session_id: uuid.UUID, user: UserContext
) -> SessionOut:
    account = await users.get(db, user.user_id)
    if account is None:  # deleted between the session lookup and now
        raise NotAuthenticated
    orgs = await organizations.list_for_user(db, user)
    return SessionOut(
        user=UserOut(id=account.id, email=account.email),
        organizations=[OrganizationOut(id=o.id, name=o.name, role=o.role) for o in orgs],
        csrf_token=new_csrf_token(settings, session_id),
    )


@router.post("/login")
async def login(
    body: LoginRequest,
    request: Request,
    response: Response,
    db: DbSession,
    hasher: HasherDep,
    limiter: RateLimiterDep,
    settings: SettingsDep,
) -> SessionOut:
    """Order of checks (ADR-0004), cheap to expensive: Fetch Metadata (middleware), body
    validation, rate limit (429, no hashing), password hash (503 if the queue is full),
    then the attempt is recorded. Every credential failure is the same 401."""
    now = utc_now()
    ip = client_ip(request)
    keys = limiter.keys(email=body.email, ip=ip)
    await limiter.check(keys, now)
    try:
        user = await auth.authenticate(db, hasher, body.email, body.password)
    except InvalidCredentials:
        await limiter.record_failure(keys, now)
        raise
    await limiter.record_success(keys[0], now)
    user_agent = request.headers.get("user-agent")
    created = await sessions.create(
        db,
        user.id,
        now=now,
        settings=settings,
        user_agent=user_agent[:_USER_AGENT_MAX] if user_agent else None,
        ip=ip,
    )
    set_session_cookie(response, created.token, settings)
    user_ctx = await enter_user_context(db, user.id)
    return await _session_out(db, settings, created.session.id, user_ctx)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    current: CsrfProtectedSession, response: Response, db: DbSession, settings: SettingsDep
) -> None:
    await sessions.delete_session(db, current.id)
    clear_session_cookie(response, settings)


@router.get("/session")
async def get_session(
    current: CurrentSessionDep, db: DbSession, settings: SettingsDep
) -> SessionOut:
    return await _session_out(db, settings, current.id, current.user)
