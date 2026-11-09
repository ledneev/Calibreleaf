import pytest
from httpx import ASGITransport, AsyncClient

from benchpress_api.errors import Conflict, DomainError, NotFound
from benchpress_api.main import create_app


class _Unmapped(DomainError):
    code = "unmapped"


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("error", "status", "code"),
    [(NotFound(), 404, "not_found"), (Conflict(), 409, "conflict"), (_Unmapped(), 400, "unmapped")],
)
async def test_domain_errors_map_to_http(error: DomainError, status: int, code: str) -> None:
    # No lifespan: this app never touches the database.
    app = create_app()

    @app.get("/_test/error")
    async def raise_error() -> None:
        raise error

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/_test/error")

    assert response.status_code == status
    assert response.json() == {"error": {"code": code}}
