"""Background jobs, launched by the worker loop (main.py) or by hand (run_triage.py).

The jobs build their dependencies from the same factories as the API lifespan
(engine/session factory, shared httpx client, GmailClient) and the same
module wiring (app.modules.<m>.deps), then disposes of them. In the loop the
engine and the HTTP client belong to the process (main.py).
"""

import asyncio
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings, settings
from app.core.exceptions import DomainError
from app.core.logging import get_logger
from app.db.session import create_engine_and_session_factory
from app.integrations.gmail.client import create_gmail_client
from app.modules.email_processing.deps import build_triage_service
from app.modules.email_processing.exceptions import (
    TriageAlreadyRunning,
    TriageInterrupted,
)
from app.modules.email_processing.schemas import TriageRunReport
from app.modules.email_processing.triage_service import (
    TriageService,
    resolve_run_mode,
)
from app.worker.state import WorkerRunStatus, WorkerStateRepository

log = get_logger(__name__)

INBOX_TRIAGE_TASK = "inbox-triage"
# Re-read before the last run: clock differences and emails Gmail indexes late.
# The history keeps the emails already done from being repeated.
WINDOW_OVERLAP = timedelta(minutes=10)


def _utc_now() -> datetime:
    return datetime.now(UTC)


async def run_email_triage(
    *,
    limit: int = 20,
    query: str | None = None,
    labels: Sequence[str] = ("INBOX",),
    dry_run: bool = True,
    reprocess: bool = False,
    config: Settings = settings,
) -> TriageRunReport:
    """One keyword-only triage run (see TriageService.run).

    Dry run unless dry_run=False AND EMAIL_TRIAGE_APPLY_KEYWORD_ACTIONS=true.
    """
    engine, session_factory = create_engine_and_session_factory(config.database_url)
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(30.0)) as http:
            service = build_triage_service(
                session_factory, create_gmail_client(http, config), config
            )
            return await service.run(
                limit=limit,
                query=query,
                labels=labels,
                dry_run=dry_run,
                reprocess=reprocess,
            )
    finally:
        await engine.dispose()


async def run_inbox_triage(
    session_factory: async_sessionmaker[AsyncSession],
    http: httpx.AsyncClient,
    config: Settings,
    *,
    stop: asyncio.Event | None = None,
    now: Callable[[], datetime] = _utc_now,
    service: TriageService | None = None,
) -> WorkerRunStatus | None:
    """One worker pass over INBOX; None if another real run was in progress.

    `last_successful_run` only moves when the pass finishes, and to the time
    it STARTED: what arrives meanwhile belongs to the next one. Failures are
    recorded in the state and raised.
    """
    dry_run = resolve_run_mode(False, config).dry_run
    states = WorkerStateRepository(session_factory)
    if service is None:
        # A new Gmail client per pass reads token.json again: a new
        # authorisation works without restarting the worker.
        gmail = create_gmail_client(http, config)
        service = build_triage_service(session_factory, gmail, config)

    started_at = now()
    state = await states.get(INBOX_TRIAGE_TASK, dry_run=dry_run)
    last = state.last_successful_run if state else None

    async def finish(
        status: WorkerRunStatus,
        *,
        error: str | None = None,
        successful_run: datetime | None = None,
    ) -> None:
        await states.finish(
            INBOX_TRIAGE_TASK,
            dry_run=dry_run,
            at=now(),
            status=status,
            error=error,
            successful_run=successful_run,
        )

    try:
        await service.run_inbox(
            since=last - WINDOW_OVERLAP if last else None,
            stop=stop,
            on_started=lambda: states.start(
                INBOX_TRIAGE_TASK, dry_run=dry_run, at=started_at
            ),
        )
    except TriageAlreadyRunning:  # the state belongs to the other run
        log.warning("worker.triage.skipped", reason="another real run in progress")
        return None
    except TriageInterrupted as exc:
        await finish(WorkerRunStatus.INTERRUPTED, error=exc.message)
        return WorkerRunStatus.INTERRUPTED
    except Exception as exc:
        try:
            await finish(WorkerRunStatus.FAILED, error=_describe(exc))
        except Exception as state_exc:  # noqa: BLE001  # e.g. the database failed
            log.warning("worker.state.not_saved", error_type=type(state_exc).__name__)
        raise
    await finish(WorkerRunStatus.SUCCEEDED, successful_run=started_at)
    return WorkerRunStatus.SUCCEEDED


def _describe(exc: Exception) -> str:
    """Unexpected errors by type only: their text could carry email data."""
    return exc.message if isinstance(exc, DomainError) else type(exc).__name__
