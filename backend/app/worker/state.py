"""State of the worker tasks: one row per task and mode (dry run or real)."""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    String,
    Text,
    UniqueConstraint,
    func,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, IdTimestampMixin


class WorkerRunStatus(StrEnum):
    RUNNING = "running"  # also after a crash, until the next attempt
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    INTERRUPTED = "interrupted"  # asked to stop before finishing


class WorkerFailureReason(StrEnum):
    CLAUDE_UNAVAILABLE = "claude_unavailable"  # cause: UnavailableCause
    GMAIL_UNAVAILABLE = "gmail_unavailable"  # cause: type of the error
    ERROR = "error"  # anything else; cause: type of the error


@dataclass(frozen=True)
class WorkerFailure:
    reason: WorkerFailureReason
    cause: str


_STATUSES = ", ".join(f"'{status.value}'" for status in WorkerRunStatus)


class WorkerState(IdTimestampMixin, Base):
    """Never holds email data: `last_error` describes the failure of the run."""

    __tablename__ = "worker_state"
    __table_args__ = (
        UniqueConstraint("task", "dry_run", name="uq_worker_state_task_dry_run"),
        CheckConstraint(f"last_status IN ({_STATUSES})", name="last_status_valid"),
    )

    task: Mapped[str] = mapped_column(String(64))
    dry_run: Mapped[bool]
    # START of the last run that finished well: how far back the next one reads.
    last_successful_run: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True)
    )
    last_started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_status: Mapped[str] = mapped_column(String(16))
    last_error: Mapped[str | None] = mapped_column(Text)
    # The last failed pass; kept after the next good ones, unlike last_error.
    last_failure_reason: Mapped[str | None] = mapped_column(String(32))
    last_failure_cause: Mapped[str | None] = mapped_column(String(64))
    last_failure_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WorkerStateRepository:
    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    async def get(self, task: str, *, dry_run: bool) -> WorkerState | None:
        stmt = select(WorkerState).where(
            WorkerState.task == task, WorkerState.dry_run.is_(dry_run)
        )
        async with self._session_factory() as session:
            return await session.scalar(stmt)

    async def start(self, task: str, *, dry_run: bool, at: datetime) -> None:
        values = {
            "last_started_at": at,
            "last_finished_at": None,
            "last_status": WorkerRunStatus.RUNNING.value,
            "last_error": None,
        }
        stmt = (
            insert(WorkerState)
            .values(task=task, dry_run=dry_run, **values)
            .on_conflict_do_update(
                index_elements=["task", "dry_run"],
                set_=values | {"updated_at": func.now()},
            )
        )
        async with self._session_factory() as session:
            await session.execute(stmt)
            await session.commit()

    async def finish(
        self,
        task: str,
        *,
        dry_run: bool,
        at: datetime,
        status: WorkerRunStatus,
        error: str | None = None,
        failure: WorkerFailure | None = None,
        successful_run: datetime | None = None,
    ) -> None:
        """`successful_run` moves last_successful_run forward, never back."""
        values: dict[str, object] = {
            "last_finished_at": at,
            "last_status": status.value,
            "last_error": error,
        }
        if failure is not None:
            values |= {
                "last_failure_reason": failure.reason.value,
                "last_failure_cause": failure.cause[:64],
                "last_failure_at": at,
            }
        stmt = (
            update(WorkerState)
            .where(WorkerState.task == task, WorkerState.dry_run.is_(dry_run))
            .values(**values)
        )
        if successful_run is not None:
            stmt = stmt.values(
                # GREATEST ignores NULLs in PostgreSQL.
                last_successful_run=func.greatest(
                    WorkerState.last_successful_run, successful_run
                )
            )
        async with self._session_factory() as session:
            await session.execute(stmt)
            await session.commit()
