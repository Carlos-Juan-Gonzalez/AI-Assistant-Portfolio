"""Integration fixtures: real PostgreSQL in a separate test database.

The URL comes from TEST_DATABASE_URL (env or .env) or, if unset, from DATABASE_URL
with a `_test` suffix on the database name (and `localhost` instead of the compose
host when running outside Docker). The database is created if missing and the schema
is recreated at startup.
"""

import base64
import os
import socket
from collections.abc import AsyncGenerator, AsyncIterator, Callable, Iterable
from contextlib import asynccontextmanager
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.api.deps import get_session_factory
from app.api.main import app, create_app
from app.core.config import Settings, get_settings, settings
from app.db.base import Base
from app.db.session import create_engine_and_session_factory
from app.integrations.claude_agent.deps import get_claude_agent
from app.integrations.gmail.client import GmailMessageRef
from app.integrations.gmail.deps import get_gmail_client
from app.integrations.gmail.exceptions import GmailMessageNotFound
from app.test.unit.fakes import FakeClaude
from app.worker import state as worker_state  # noqa: F401  # registers its table


class FakeGmailClient:
    """In-memory stand-in for GmailClient: tests never call Google."""

    WRITES = frozenset({"trash", "create_label", "modify_labels"})

    def __init__(self) -> None:
        self.messages: dict[str, dict[str, Any]] = {}  # ordered: the first one is the most recent
        self.calls: list[tuple[str, Any]] = []
        self.labels: list[dict[str, Any]] = [
            {"id": name, "name": name, "type": "system"}
            for name in ("INBOX", "UNREAD", "SPAM")
        ]

    @property
    def writes(self) -> list[tuple[str, Any]]:
        return [call for call in self.calls if call[0] in self.WRITES]

    def add_message(
        self,
        gmail_id: str,
        *,
        subject: str = "Subject",
        labels: Iterable[str] = ("INBOX",),
        body: str = "hello",
        sender: str = "Sender <sender@example.com>",
    ) -> dict[str, Any]:
        message = {
            "id": gmail_id,
            "threadId": f"thread-{gmail_id}",
            "labelIds": list(labels),
            "snippet": f"snippet {gmail_id}",
            "payload": {
                "mimeType": "multipart/alternative",
                "headers": [
                    {"name": "From", "value": sender},
                    {"name": "Subject", "value": subject},
                    {"name": "Date", "value": "Fri, 11 Dec 2026 08:08:37 +0000"},
                ],
                "parts": [
                    {
                        "mimeType": "text/plain",
                        "body": {
                            "size": len(body),
                            "data": base64.urlsafe_b64encode(body.encode())
                            .decode()
                            .rstrip("="),
                        },
                    }
                ],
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

    async def list_labels(self) -> list[dict[str, Any]]:
        self.calls.append(("list_labels", None))
        return list(self.labels)

    async def create_label(self, name: str) -> dict[str, Any]:
        self.calls.append(("create_label", name))
        label = {"id": f"Label_{len(self.labels)}", "name": name, "type": "user"}
        self.labels.append(label)
        return label

    async def modify_labels(
        self, message_id: str, *, add: Iterable[str] = (), remove: Iterable[str] = ()
    ) -> dict[str, Any]:
        add, remove = list(add), list(remove)
        self.calls.append(
            ("modify_labels", {"id": message_id, "add": add, "remove": remove})
        )
        message = self.messages[message_id]
        message["labelIds"] = [x for x in message["labelIds"] if x not in remove] + add
        return {"id": message_id, "labelIds": message["labelIds"]}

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
        # Not drop_all: it does not know tables that the models no longer have.
        await conn.execute(text("DROP SCHEMA public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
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
def claude() -> FakeClaude:
    """Only called with email_triage_agent_enabled=True (off by default)."""
    return FakeClaude()


@pytest.fixture
async def client(
    session_factory: async_sessionmaker[AsyncSession],
    gmail: FakeGmailClient,
    claude: FakeClaude,
) -> AsyncIterator[AsyncClient]:
    # ASGITransport does not run the lifespan: test dependencies are injected here.
    app.dependency_overrides[get_session_factory] = lambda: session_factory
    app.dependency_overrides[get_gmail_client] = lambda: gmail
    app.dependency_overrides[get_claude_agent] = lambda: claude
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
    app.dependency_overrides.clear()


ClientFactory = Callable[..., Any]


@pytest.fixture
def make_client(
    session_factory: async_sessionmaker[AsyncSession],
    gmail: FakeGmailClient,
    claude: FakeClaude,
) -> ClientFactory:
    """Client for an app built with create_app(config), e.g. another APP_ENV,
    or for the shared app with other settings (apply_keyword_actions...)."""

    @asynccontextmanager
    async def factory(
        config: Settings | None = None, *, application: FastAPI | None = None
    ) -> AsyncGenerator[AsyncClient]:
        target = application or create_app(config or settings)
        target.dependency_overrides[get_session_factory] = lambda: session_factory
        target.dependency_overrides[get_gmail_client] = lambda: gmail
        target.dependency_overrides[get_claude_agent] = lambda: claude
        if config is not None:
            target.dependency_overrides[get_settings] = lambda: config
        try:
            transport = ASGITransport(app=target)
            async with AsyncClient(transport=transport, base_url="http://test") as ac:
                yield ac
        finally:
            target.dependency_overrides.clear()

    return factory


def text_signals(*values: str, strength: str = "strong") -> list[dict[str, str]]:
    """Text signals as the API receives them."""
    return [{"type": "text", "strength": strength, "value": v} for v in values]


def with_settings(**values: Any) -> Settings:
    return settings.model_copy(update=values)
