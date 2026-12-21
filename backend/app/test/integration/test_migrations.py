"""Alembic migrations on their own database (<db>_migrations_test).

The other integration tests build the schema with create_all; these run the
real migrations: schema, seed data and downgrade.
"""

import asyncio
from collections.abc import AsyncIterator

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import make_url, text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from app.modules.email_processing.classifiers.keyword import normalize_keyword
from app.test.integration.conftest import TEST_DATABASE_URL, _ensure_database_exists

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
    await alembic("upgrade", "head")
    yield engine
    await engine.dispose()


async def test_seed_rules(engine: AsyncEngine) -> None:
    async with engine.connect() as conn:
        groups = (
            await conn.execute(
                text(
                    "SELECT label, fields, min_matches, is_active FROM keyword_rule_groups ORDER BY id"
                )
            )
        ).all()
        keywords = (
            await conn.execute(
                text(
                    "SELECT g.label, k.keyword, k.normalized_keyword FROM keyword_rule_keywords k "
                    "JOIN keyword_rule_groups g ON g.id = k.group_id ORDER BY k.id"
                )
            )
        ).all()

    assert [g.label for g in groups] == ["invoice", "security", "meeting", "shipping"]
    assert all(
        g.fields == ["subject", "body"] and g.min_matches == 1 and g.is_active
        for g in groups
    )
    counts = {label: sum(k.label == label for k in keywords) for label, *_ in groups}
    assert counts == {"invoice": 7, "security": 7, "meeting": 6, "shipping": 7}
    assert ("security", "código de verificación", "codigo de verificacion") in keywords
    # The seed's normalized values are what the classifier's function produces.
    assert all(k.normalized_keyword == normalize_keyword(k.keyword) for k in keywords)


async def test_constraints_and_sequences_after_seed(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        new_id = await conn.scalar(
            text(
                "INSERT INTO keyword_rule_groups (label, fields, min_matches) "
                "VALUES ('travel', ARRAY['subject'], 1) RETURNING id"
            )
        )
        assert new_id == 5  # the sequence continues after the seeded ids
    with pytest.raises(Exception, match="uq_keyword_rule_groups_lower_label"):
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO keyword_rule_groups (label, fields, min_matches) VALUES ('INVOICE', ARRAY['body'], 1)"
                )
            )
    with pytest.raises(
        Exception, match="uq_keyword_rule_keywords_group_id_normalized_keyword"
    ):
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO keyword_rule_keywords (group_id, keyword, normalized_keyword) "
                    "VALUES (1, 'FACTURA', 'factura')"
                )
            )


async def test_downgrade_and_upgrade_again(engine: AsyncEngine) -> None:
    await alembic("downgrade", "f3317540909e")
    async with engine.connect() as conn:
        tables = set(
            (
                await conn.execute(
                    text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
                )
            ).scalars()
        )
    assert "triage_results" not in tables and "emails" in tables
    await alembic("upgrade", "head")
