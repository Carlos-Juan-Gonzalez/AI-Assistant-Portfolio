from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError

from app.api.main import app
from app.core.config import Settings, settings

DISALLOWED_ORIGIN = "http://evil.example"


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    # ASGITransport does not run the lifespan: /health needs no dependencies.
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as ac:
        yield ac


@pytest.fixture
def allowed_origin() -> str:
    assert settings.cors_origins, "CORS_ORIGINS is empty"
    return settings.cors_origins[0]


async def test_preflight_from_allowed_origin_gets_cors_headers(
    client: AsyncClient, allowed_origin: str
) -> None:
    response = await client.options(
        "/health",
        headers={"Origin": allowed_origin, "Access-Control-Request-Method": "GET"},
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == allowed_origin
    assert "GET" in response.headers["access-control-allow-methods"]


async def test_request_from_allowed_origin_gets_cors_headers(
    client: AsyncClient, allowed_origin: str
) -> None:
    response = await client.get("/health", headers={"Origin": allowed_origin})

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == allowed_origin


async def test_disallowed_origin_gets_no_cors_headers(client: AsyncClient) -> None:
    preflight = await client.options(
        "/health",
        headers={"Origin": DISALLOWED_ORIGIN, "Access-Control-Request-Method": "GET"},
    )
    response = await client.get("/health", headers={"Origin": DISALLOWED_ORIGIN})

    assert preflight.status_code == 400
    assert "access-control-allow-origin" not in preflight.headers
    assert "access-control-allow-origin" not in response.headers


def test_wildcard_origin_is_rejected() -> None:
    with pytest.raises(ValidationError, match="not '\\*'"):
        Settings(
            database_url="postgresql+asyncpg://u:p@localhost/db", cors_origins=["*"]
        )


def test_default_origins_are_the_local_vite_dev_server() -> None:
    default = Settings.model_fields["cors_origins"].default
    assert default == ["http://localhost:5173", "http://127.0.0.1:5173"]
