"""Integration fixtures: real PostgreSQL in a separate test database.

The URL comes from TEST_DATABASE_URL (env or .env) or, if unset, from DATABASE_URL
with a `_test` suffix on the database name (and `localhost` instead of the compose
host when running outside Docker). The database is created if missing and the schema
is recreated at startup.
"""

import os
import socket
from collections.abc import AsyncIterator, Iterable
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.api.deps import get_session_factory
from app.api.main import app
from app.core.config import settings
from app.db.base import Base
from app.db.session import create_engine_and_session_factory
from app.integrations.gmail.client import GmailMessageRef
from app.integrations.gmail.deps import get_gmail_client
from app.integrations.gmail.exceptions import GmailMessageNotFound


class FakeGmailClient:
    """In-memory stand-in for GmailClient: tests never call Google."""

    def __init__(self) -> None:
        self.messages: dict[str, dict[str, Any]] = {}  # ordered: the first one is the most recent
        self.calls: list[tuple[str, Any]] = []

    def add_message(
        self, gmail_id: str, *, subject: str = "Subject", labels: Iterable[str] = ("INBOX",)
    ) -> dict[str, Any]:
        message = {
            "id": gmail_id,
            "threadId": f"thread-{gmail_id}",
            "labelIds": list(labels),
            "snippet": f"snippet {gmail_id}",
            "payload": {
                "mimeType": "multipart/alternative",
                "headers": [
                    {"name": "From", "value": "Sender <sender@example.com>"},
                    {"name": "Subject", "value": subject},
                    {"name": "Date", "value": "Fri, 11 Dec 2026 08:08:37 +0000"},
                ],
                "parts": [{"mimeType": "text/plain", "body": {"size": 5, "data": "aGVsbG8"}}],
            },
        }
        self.messages[gmail_id] = message
        return message

    async def iter_messages(
        self, *, query: str | None = None, label_ids: Iterable[str] = (), limit: int | None = None,
        page_size: int = 100,
    ) -> AsyncIterator[GmailMessageRef]:
        labels = set(label_ids)
        self.calls.append(("iter_messages", {"query": query, "labels": labels, "limit": limit}))
        matching = [m for m in self.messages.values() if labels <= set(m["labelIds"])]
        for message in matching[:limit]:
            yield GmailMessageRef.model_validate(message)

    async def get_message(self, message_id: str, **kwargs: Any) -> dict[str, Any]:
        self.calls.append(("get_message", {"id": message_id, **kwargs}))
        if message_id not in self.messages:
            raise GmailMessageNotFound(message_id)
        message = self.messages[message_id]
        if kwargs.get("format") == "metadata":  # like Gmail: no parts
            payload = {k: v for k, v in message["payload"].items() if k != "parts"}
            return {**message, "payload": payload}
        return message

    async def trash(self, message_id: str) -> dict[str, Any]:
        self.calls.append(("trash", message_id))
        if message_id not in self.messages:
            raise GmailMessageNotFound(message_id)
        message = self.messages[message_id]
        message["labelIds"] = [label for label in message["labelIds"] if label != "INBOX"]
        message["labelIds"].append("TRASH")
        return {"id": message_id, "labelIds": message["labelIds"]}


def _resolvable(host: str) -> bool:
    try:
        socket.getaddrinfo(host, None)
    except OSError:
        return False
    return True


def _test_database_url() -> str:
    if explicit := os.getenv("TEST_DATABASE_URL") or settings.test_database_url:
        return explicit
    url = make_url(settings.database_url)
    # DATABASE_URL points to the compose service ("db"), which only resolves inside
    # Docker. When running pytest on the host, fall back to the published port.
    if url.host and not _resolvable(url.host):
        url = url.set(host="localhost")
    url = url.set(database=f"{url.database}_test")
    return url.render_as_string(hide_password=False)


TEST_DATABASE_URL = _test_database_url()


async def _ensure_database_exists(url: str) -> None:
    target = make_url(url)
    admin = create_async_engine(
        target.set(database="postgres"), isolation_level="AUTOCOMMIT"
    )
    try:
        async with admin.connect() as conn:
            exists = await conn.scalar(
                text("SELECT 1 FROM pg_database WHERE datname = :name"),
                {"name": target.database},
            )
            if not exists:
                await conn.execute(text(f'CREATE DATABASE "{target.database}"'))
    finally:
        await admin.dispose()


@pytest.fixture(scope="session")
async def session_factory() -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    database = make_url(TEST_DATABASE_URL).database or ""
    # Safety guard: these fixtures DROP every table.
    assert database.endswith("_test"), f"The test database name must end with _test: {database!r}"

    await _ensure_database_exists(TEST_DATABASE_URL)
    engine, factory = create_engine_and_session_factory(TEST_DATABASE_URL)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)

    yield factory

    await engine.dispose()


@pytest.fixture(autouse=True)
async def _clean_tables(session_factory: async_sessionmaker[AsyncSession]) -> None:
    tables = ", ".join(f'"{table.name}"' for table in Base.metadata.sorted_tables)
    async with session_factory() as session:
        await session.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
        await session.commit()


@pytest.fixture
def gmail() -> FakeGmailClient:
    return FakeGmailClient()


@pytest.fixture
async def client(
    session_factory: async_sessionmaker[AsyncSession],
    gmail: FakeGmailClient,
) -> AsyncIterator[AsyncClient]:
    # ASGITransport does not run the lifespan: test dependencies are injected here.
    app.dependency_overrides[get_session_factory] = lambda: session_factory
    app.dependency_overrides[get_gmail_client] = lambda: gmail
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
    app.dependency_overrides.clear()
