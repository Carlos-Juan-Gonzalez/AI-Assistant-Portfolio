"""Alembic migrations on their own database (<db>_migrations_test).

The other integration tests build the schema with create_all; these run the
real migrations: schema, seed data, existing data and downgrade.
"""

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import Connection, make_url, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    async_sessionmaker,
    create_async_engine,
)

from app.db.base import Base
from app.modules.email_processing.repository import KeywordRuleRepository
from app.test.integration.conftest import TEST_DATABASE_URL, _ensure_database_exists
from app.worker.state import WorkerRunStatus, WorkerStateRepository

OLD_RULES = "7a4c2e91b3d5"  # keywords, fields and min_matches
SIGNALS = "c5d81f0a6b27"
WORKER_STATE = "e2b94d70c518"
AGENT_TRIAGE = "b8f3a6d20e74"
BACKEND_DIR = __file__.split("app")[0]
_url = make_url(TEST_DATABASE_URL)
MIGRATIONS_URL = _url.set(
    database=f"{(_url.database or '').removesuffix('_test')}_migrations_test"
).render_as_string(hide_password=False)


def alembic_config() -> Config:
    # No ini file: alembic's fileConfig would reset the app's logging.
    config = Config()
    config.set_main_option("script_location", f"{BACKEND_DIR}app/alembic")
    config.attributes["database_url"] = MIGRATIONS_URL
    return config


async def alembic(cmd: str, revision: str) -> None:
    # env.py runs its own event loop: keep it out of the test's loop.
    await asyncio.to_thread(getattr(command, cmd), alembic_config(), revision)


@pytest.fixture
async def engine() -> AsyncIterator[AsyncEngine]:
    assert MIGRATIONS_URL.rsplit("/", 1)[-1].endswith("_test")
    await _ensure_database_exists(MIGRATIONS_URL)
    engine = create_async_engine(MIGRATIONS_URL)
    async with engine.begin() as conn:  # start from an empty database
        await conn.execute(text("DROP SCHEMA public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
    yield engine
    await engine.dispose()


async def rows(engine: AsyncEngine, sql: str) -> list[dict[str, Any]]:
    async with engine.connect() as conn:
        return [dict(row) for row in (await conn.execute(text(sql))).mappings()]


async def execute(engine: AsyncEngine, sql: str) -> None:
    async with engine.begin() as conn:
        await conn.execute(text(sql))


async def test_seeded_groups(engine: AsyncEngine) -> None:
    await alembic("upgrade", "head")

    groups = await rows(engine, "SELECT * FROM keyword_rule_groups ORDER BY priority")
    assert [(g["label"], g["priority"]) for g in groups] == [
        ("Seguridad", 10),
        ("Trabajo/Procesos", 20),
        ("Trabajo/Ofertas", 30),
        ("Facturas", 40),
        ("Compras", 50),
        ("Citas", 60),
        ("Desarrollo", 70),
    ]
    assert all(g["is_active"] for g in groups)

    # The application reads them, and agrees with the normalized values stored.
    repository = KeywordRuleRepository(async_sessionmaker(engine))
    assert len(await repository.list_active_rules()) == 7
    for group in await repository.list_groups():
        for signal in group.signals:
            assert signal.normalized_value == signal.to_signal().normalized


async def test_models_and_migrations_agree(engine: AsyncEngine) -> None:
    await alembic("upgrade", "head")

    def differences(connection: Connection) -> list[Any]:
        return compare_metadata(MigrationContext.configure(connection), Base.metadata)

    async with engine.connect() as conn:
        assert await conn.run_sync(differences) == []


async def test_constraints(engine: AsyncEngine) -> None:
    await alembic("upgrade", "head")
    insert_signal = (
        "INSERT INTO keyword_rule_signals (group_id, type, strength, value, normalized_value) "
        "SELECT id, '{}', '{}', 'X', 'tu factura' FROM keyword_rule_groups WHERE label = 'Facturas'"
    )
    for sql, constraint in [
        (
            "INSERT INTO keyword_rule_groups (label, priority) VALUES ('FACTURAS', 1)",
            "uq_keyword_rule_groups_lower_label",
        ),
        (
            "INSERT INTO keyword_rule_groups (label, priority) VALUES ('x', 0)",
            "ck_keyword_rule_groups_priority_positive",
        ),
        # Same type and text, even with another strength.
        (
            insert_signal.format("text", "strong"),
            "uq_keyword_rule_signals_group_id_type_normalized_value",
        ),
        (insert_signal.format("body", "weak"), "ck_keyword_rule_signals_type_valid"),
        (
            insert_signal.format("sender", "medium"),
            "ck_keyword_rule_signals_strength_valid",
        ),
    ]:
        with pytest.raises(Exception, match=constraint):
            await execute(engine, sql)


async def test_upgrade_replaces_all_the_rules_and_keeps_the_history(
    engine: AsyncEngine,
) -> None:
    await alembic("upgrade", OLD_RULES)
    # A group created through the API, besides the four seeded ones.
    await execute(
        engine,
        "INSERT INTO keyword_rule_groups (label, fields, min_matches) "
        "VALUES ('job', ARRAY['subject'], 1)",
    )
    await execute(
        engine,
        "INSERT INTO keyword_rule_keywords (group_id, keyword, normalized_keyword) "
        "VALUES (5, 'Empleo', 'empleo')",
    )
    for gmail_id, group_id, category in [("m1", 5, "'job'"), ("m2", "NULL", "NULL")]:
        await execute(
            engine,
            "INSERT INTO triage_results (batch_id, gmail_id, source, status, dry_run, "
            "rule_group_id, category, matched_keywords, mark_as_read, added_labels, "
            "removed_labels, labels_to_create) VALUES ('b', "
            f"'{gmail_id}', 'keyword', 'dry_run', true, {group_id}, {category}, "
            """'[{"keyword": "Empleo", "field": "subject", "count": 1}]', """
            "false, '{}', '{}', '{}')",
        )
    history_sql = "SELECT * FROM triage_results ORDER BY id"
    history = await rows(engine, history_sql)

    await alembic("upgrade", SIGNALS)

    assert await rows(engine, history_sql) == history  # untouched, rule_group_id too
    groups = await rows(engine, "SELECT id, label FROM keyword_rule_groups")
    assert len(groups) == 7
    assert not {g["label"] for g in groups} & {"job", "invoice", "security"}
    assert min(g["id"] for g in groups) > 5  # old ids are not reused

    # Downgrade: previous schema without rules; only the links to groups are lost.
    await alembic("downgrade", OLD_RULES)
    assert await rows(engine, "SELECT * FROM keyword_rule_groups") == []
    assert await rows(engine, "SELECT * FROM keyword_rule_keywords") == []
    assert await rows(engine, history_sql) == [
        row | {"rule_group_id": None} for row in history
    ]
    await alembic("upgrade", SIGNALS)
    assert len(await rows(engine, "SELECT id FROM keyword_rule_groups")) == 7


async def test_worker_state(engine: AsyncEngine) -> None:
    await alembic("upgrade", "head")
    states = WorkerStateRepository(async_sessionmaker(engine))
    at = datetime(2026, 12, 25, tzinfo=UTC)
    for dry_run in (True, False, False):  # one row per task and mode
        await states.start("t", dry_run=dry_run, at=at)
    await states.finish("t", dry_run=False, at=at, status=WorkerRunStatus.FAILED)
    assert await rows(
        engine, "SELECT dry_run, last_status FROM worker_state ORDER BY dry_run"
    ) == [
        {"dry_run": False, "last_status": "failed"},
        {"dry_run": True, "last_status": "running"},
    ]
    with pytest.raises(Exception, match="ck_worker_state_last_status_valid"):
        await execute(engine, "UPDATE worker_state SET last_status = 'x'")

    await alembic("downgrade", SIGNALS)
    tables = await rows(
        engine, "SELECT tablename FROM pg_tables WHERE tablename = 'worker_state'"
    )
    assert tables == []


async def test_agent_triage(engine: AsyncEngine) -> None:
    def result(status: str, source: str) -> str:
        return (
            "INSERT INTO triage_results (batch_id, gmail_id, source, status, dry_run, "
            "matched_keywords, mark_as_read, added_labels, removed_labels, "
            f"labels_to_create) VALUES ('b', 'm1', '{source}', '{status}', false, "
            "'[]', false, '{}', '{}', '{}')"
        )

    def decision(status: str, reason: str) -> str:
        return (
            "INSERT INTO triage_decisions (result_id, dry_run, gmail_id, status, "
            "reason, question, suggestions) SELECT min(id), false, 'm1', "
            f"'{status}', '{reason}', '?', '[]' FROM triage_results"
        )

    await alembic("upgrade", WORKER_STATE)
    await execute(engine, result("needs_review", "none"))
    with pytest.raises(Exception, match="ck_triage_results_status_valid"):
        await execute(engine, result("quarantined", "none"))

    await alembic("upgrade", AGENT_TRIAGE)
    await execute(engine, result("quarantined", "guardrail"))
    await execute(engine, result("applied", "user"))
    history = "SELECT status, source, guardrail_signals FROM triage_results ORDER BY id"
    assert await rows(engine, history) == [
        {"status": status, "source": source, "guardrail_signals": []}
        for status, source in [
            ("needs_review", "none"),
            ("quarantined", "guardrail"),
            ("applied", "user"),
        ]
    ]
    await execute(engine, decision("pending", "uncertain"))
    for sql, constraint in [
        (result("x", "none"), "ck_triage_results_status_valid"),
        (result("applied", "x"), "ck_triage_results_source_valid"),
        (decision("superseded", "x"), "ck_triage_decisions_reason_valid"),
        (decision("resolved", "uncertain"), "ck_triage_decisions_resolved_at_set"),
        # One open question per email.
        (decision("pending", "uncertain"), "uq_triage_decisions_pending_gmail_id"),
    ]:
        with pytest.raises(Exception, match=constraint):
            await execute(engine, sql)

    await alembic("downgrade", WORKER_STATE)
    assert await rows(engine, "SELECT status, source FROM triage_results ORDER BY id") == [
        {"status": "needs_review", "source": "none"},
        {"status": "needs_review", "source": "none"},
        {"status": "applied", "source": "agent"},
    ]
    await alembic("upgrade", "head")


async def test_downgrade_to_before_the_rules(engine: AsyncEngine) -> None:
    await alembic("upgrade", "head")
    await alembic("downgrade", "f3317540909e")
    tables = await rows(
        engine, "SELECT tablename FROM pg_tables WHERE schemaname = 'public'"
    )
    names = {table["tablename"] for table in tables}
    assert "triage_results" not in names and "emails" in names
    await alembic("upgrade", "head")
