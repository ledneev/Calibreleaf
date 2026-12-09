from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

import httpx2
from fastapi import FastAPI
from fastapi.routing import APIRoute
from pydantic import BaseModel
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from benchpress_api import http_errors
from benchpress_api.db import (
    assert_role_subject_to_rls,
    create_engine,
    create_session_factory,
)
from benchpress_api.errors import ProviderKeyChecksBusy, UploadsBusy
from benchpress_api.providers.groq import GroqKeyChecker, provider_client
from benchpress_api.routers import auth as auth_router
from benchpress_api.routers import budget as budget_router
from benchpress_api.routers import datasets as datasets_router
from benchpress_api.routers import experiments as experiments_router
from benchpress_api.routers import invitations as invitations_router
from benchpress_api.routers import limits as limits_router
from benchpress_api.routers import members as members_router
from benchpress_api.routers import orgs as orgs_router
from benchpress_api.routers import projects as projects_router
from benchpress_api.routers import prompts as prompts_router
from benchpress_api.routers import provider_keys as provider_keys_router
from benchpress_api.run_settings import RunSettings, load_run_settings
from benchpress_api.security.csrf import FetchMetadataMiddleware
from benchpress_api.security.in_flight import InFlight, KeyedSlots, Slots
from benchpress_api.security.key_cipher import load_key_cipher
from benchpress_api.security.passwords import PasswordHasher
from benchpress_api.security.rate_limit import RateLimiter
from benchpress_api.settings import Settings, load_settings


def operation_id(route: APIRoute) -> str:
    """Use the handler name as operationId, so generated client functions read well."""
    return route.name


class HealthResponse(BaseModel):
    status: str


def create_app(
    settings: Settings | None = None,
    run_settings: RunSettings | None = None,
    *,
    provider_transport: httpx2.AsyncBaseTransport | None = None,
) -> FastAPI:
    """Application factory; run it with `benchpress serve` (cli.py), not plain uvicorn.

    There is no module-level app: importing this module must not read the environment,
    which is required (BENCHPRESS_ENVIRONMENT has no default).
    """
    app_settings = settings or load_settings()
    app_run_settings = run_settings or load_run_settings()
    key_cipher = load_key_cipher(app_settings.environment)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        engine = create_engine(
            app_settings.database_url.get_secret_value(),
            pool_size=app_settings.database_pool_size,
            max_overflow=app_settings.database_max_overflow,
            pool_timeout=app_settings.database_pool_timeout,
        )
        try:
            await assert_role_subject_to_rls(engine)
            hasher = PasswordHasher(app_settings)
            await hasher.init_dummy_hash()
            session_factory = create_session_factory(engine)
            app.state.session_factory = session_factory
            app.state.password_hasher = hasher
            app.state.rate_limiter = RateLimiter(app_settings, session_factory)
            async with provider_client(provider_transport) as transport_client:
                app.state.provider_key_checker = GroqKeyChecker(transport_client)
                yield
        finally:
            await engine.dispose()

    app = FastAPI(
        title="BenchPress API", lifespan=lifespan, generate_unique_id_function=operation_id
    )

    # One organization cannot occupy the shared Groq pool on its own.
    app.state.provider_key_slots = KeyedSlots(2, retry_after=1, busy=ProviderKeyChecksBusy)
    app.state.key_cipher = key_cipher
    app.state.settings = app_settings
    app.state.run_settings = app_run_settings
    # One password hash per invitation token at a time (accept-new).
    app.state.invitation_hashing = InFlight()
    app.state.upload_slots = Slots(app_settings.dataset_max_concurrent_uploads)
    # One upload at a time per user, so one account cannot take every slot.
    app.state.uploads_per_user = InFlight(retry_after=5, busy=UploadsBusy)
    # And at most dataset_uploads_per_org per organization, so no tenant takes all slots.
    app.state.uploads_per_org = KeyedSlots(app_settings.dataset_uploads_per_org)
    http_errors.install(app)
    app.add_middleware(FetchMetadataMiddleware, allowed_origin=app_settings.allowed_origin)
    # Added last, so it runs first: every later layer sees the real client address.
    # Only the listed proxies are trusted; settings reject '*'.
    app.add_middleware(ProxyHeadersMiddleware, trusted_hosts=app_settings.forwarded_allow_ips)

    @app.get("/health")
    async def health() -> HealthResponse:
        return HealthResponse(status="ok")

    app.include_router(auth_router.router)
    app.include_router(budget_router.router)
    app.include_router(limits_router.router)
    app.include_router(orgs_router.router)
    app.include_router(invitations_router.router)
    app.include_router(invitations_router.public_router)
    app.include_router(members_router.router)
    app.include_router(projects_router.router)
    app.include_router(datasets_router.router)
    app.include_router(prompts_router.router)
    app.include_router(provider_keys_router.router)
    app.include_router(experiments_router.router)
    app.include_router(experiments_router.models_router)

    return app
