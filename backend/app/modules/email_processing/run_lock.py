"""Only one real triage run at a time, whoever starts it (worker, API, console).

A PostgreSQL advisory lock tied to a transaction that stays open during the
run: it is released when the run ends or its process dies, without cleanup.
"""

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.email_processing.exceptions import TriageAlreadyRunning

# Arbitrary, but fixed: every process must use the same key.
REAL_RUN_LOCK_KEY = 7_214_001

EnsureHeld = Callable[[], Awaitable[None]]


class TriageRunLock:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    @asynccontextmanager
    async def hold(self) -> AsyncGenerator[EnsureHeld]:
        """Raises TriageAlreadyRunning if it is taken; never waits.

        Yields a check to call before each write: it fails if the connection
        that holds the lock was lost.
        """
        async with self._session_factory() as session:
            stmt = select(func.pg_try_advisory_xact_lock(REAL_RUN_LOCK_KEY))
            if not await session.scalar(stmt):
                raise TriageAlreadyRunning
            one_at_a_time = asyncio.Lock()  # a session is not concurrency-safe

            async def ensure_held() -> None:
                async with one_at_a_time:
                    await session.execute(text("SELECT 1"))

            yield ensure_held
