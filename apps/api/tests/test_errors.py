import pytest
from httpx import ASGITransport, AsyncClient

from benchpress_api.errors import Conflict, DomainError, HashingBusy, NotFound, WeakPassword
from benchpress_api.main import create_app
from benchpress_api.settings import Settings


class _Unmapped(DomainError):
    code = "unmapped"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("error", "status", "code"),
    [(NotFound(), 404, "not_found"), (Conflict(), 409, "conflict"), (_Unmapped(), 400, "unmapped")],
)
async def test_domain_errors_map_to_http(error: DomainError, status: int, code: str) -> None:
    # No lifespan: this app never touches the database.
    app = create_app(Settings(environment="dev"))

    @app.get("/_test/error")
    async def raise_error() -> None:
        raise error

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/_test/error")

    assert response.status_code == status
    assert response.json() == {"error": {"code": code}}


@pytest.mark.anyio
async def test_retry_later_sets_retry_after_and_weak_password_has_reason() -> None:
    app = create_app(Settings(environment="dev"))

    @app.get("/_test/busy")
    async def busy() -> None:
        raise HashingBusy(retry_after=2)

    @app.get("/_test/weak")
    async def weak() -> None:
        raise WeakPassword("too_common")

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        busy_response = await client.get("/_test/busy")
        weak_response = await client.get("/_test/weak")

    assert busy_response.status_code == 503
    assert busy_response.headers["Retry-After"] == "2"
    assert busy_response.json() == {"error": {"code": "hashing_busy"}}
    assert weak_response.status_code == 422
    assert weak_response.json() == {"error": {"code": "weak_password", "reason": "too_common"}}


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/api/auth/login", {"email": "a@b.c", "password": "S3CRET-" * 30}),
        (
            "/api/invitations/accept-new",
            {"token": "T0KEN-" * 40, "email": "a@b.c", "password": "x"},
        ),
    ],
)
async def test_validation_errors_do_not_echo_submitted_values(
    client: AsyncClient, path: str, body: dict[str, str]
) -> None:
    # Security review of PR #11, L6.
    response = await client.post(path, json=body)

    assert response.status_code == 422
    assert "S3CRET-" not in response.text and "T0KEN-" not in response.text
    detail = response.json()["detail"]
    assert detail and all("input" not in error for error in detail)
    assert {"loc", "msg", "type"} <= set(detail[0])
