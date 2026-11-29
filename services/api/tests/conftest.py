import os
import subprocess
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import httpx
import pytest
from sqlalchemy import text

from ovas_api.config import get_settings
from ovas_api.db import get_engine
from ovas_api.main import app

from .fake_provider import FakeProviderServer, serve_fake_provider
from .test_tools import server  # noqa: F401  (a local HTTP server for tool tests)

API_DIR = Path(__file__).resolve().parents[1]
ORIGIN = "http://localhost:5173"


@pytest.fixture(scope="session", autouse=True)
def migrated_database():
    """Bring the test database (make test-db) down and up again once per run."""
    assert "test" in os.environ.get("OVAS_DATABASE_URL", ""), "run API tests via `make test`"
    ini = str(API_DIR / "alembic.ini")
    subprocess.run(["alembic", "-c", ini, "downgrade", "base"], check=True, cwd=API_DIR)
    subprocess.run(["alembic", "-c", ini, "upgrade", "head"], check=True, cwd=API_DIR)


@pytest.fixture(autouse=True)
async def clean_tables(migrated_database):
    async with get_engine().begin() as conn:
        tables = (
            await conn.execute(
                text(
                    "SELECT tablename FROM pg_tables WHERE schemaname = 'public' "
                    "AND tablename <> 'alembic_version'"
                )
            )
        ).scalars()
        names = ", ".join(tables)
        if names:
            await conn.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))


def make_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        headers={"origin": ORIGIN},
    )


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    async with make_client() as c:
        yield c


async def signup(c: httpx.AsyncClient, email: str, password: str = "correct horse battery") -> dict:
    res = await c.post("/v1/auth/signup", json={"email": email, "password": password})
    assert res.status_code == 201, res.text
    return res.json()


@pytest.fixture(name="make_client")
def make_client_fixture():
    return make_client


@pytest.fixture(name="signup")
def signup_fixture():
    return signup


@pytest.fixture
def fake_provider(monkeypatch) -> Iterator[FakeProviderServer]:
    """The fake Google/Notion (tests/fake_provider.py) with every provider setting pointed at it.

    OAuth endpoints go straight to the fake. API hosts stay the real ones (`*.googleapis.com`,
    `api.notion.com`), so tools and templates keep their real URLs and the host lock is tested as
    in production; `OVAS_*_API_BASE_URL` then routes connected calls to the fake. Also sets
    OVAS_SECRET_KEY and lets tools call 127.0.0.1.
    """
    with serve_fake_provider() as fake:
        s = get_settings()
        base = fake.base_url
        monkeypatch.setattr(s, "secret_key", "test-secret-key")
        monkeypatch.setattr(s, "tool_allowed_hosts", [*s.tool_allowed_hosts, fake.host])
        monkeypatch.setattr(s, "google_authorize_url", f"{base}/o/oauth2/v2/auth")
        monkeypatch.setattr(s, "google_token_url", f"{base}/token")
        monkeypatch.setattr(s, "google_userinfo_url", f"{base}/v1/userinfo")
        monkeypatch.setattr(s, "google_api_base_url", base)
        monkeypatch.setattr(s, "notion_authorize_url", f"{base}/v1/oauth/authorize")
        monkeypatch.setattr(s, "notion_token_url", f"{base}/v1/oauth/token")
        monkeypatch.setattr(s, "notion_api_base_url", base)
        yield fake


@pytest.fixture
async def owner(client: httpx.AsyncClient) -> httpx.AsyncClient:
    """A client signed in as the workspace owner."""
    await signup(client, "owner@example.com")
    return client
