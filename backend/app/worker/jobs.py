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
from app.integrations.claude_agent.client import (
    ClaudeAgentClient,
    create_claude_agent_client,
)
from app.integrations.gmail.client import create_gmail_client
from app.integrations.gmail.exceptions import GmailError
from app.modules.email_processing.deps import build_triage_service
from app.modules.email_processing.exceptions import (
    TriageAlreadyRunning,
    TriageInterrupted,
)
from app.modules.email_processing.run_mode import resolve_run_mode
from app.modules.email_processing.schemas import TriageRunReport
from app.modules.email_processing.triage_service import TriageService
from app.worker.state import (
    WorkerFailure,
    WorkerFailureReason,
    WorkerRunStatus,
    WorkerStateRepository,
)

log = get_logger(__name__)

INBOX_TRIAGE_TASK = "inbox-triage"
# Re-read before the last run: clock differences and emails Gmail indexes late.
# The history keeps the emails already done from being repeated.
WINDOW_OVERLAP = timedelta(minutes=10)


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _agent_client(config: Settings) -> ClaudeAgentClient | None:
    """Only while the agent is enabled: it creates its data directory."""
    if not config.email_triage_agent_enabled:
        return None
    return create_claude_agent_client(config)


async def run_email_triage(
    *,
    limit: int = 20,
    query: str | None = None,
    labels: Sequence[str] = ("INBOX",),
    dry_run: bool = True,
    reprocess: bool = False,
    config: Settings = settings,
) -> TriageRunReport:
    """One manual triage run (see TriageService.run).

    Dry run unless dry_run=False AND the setting of each origin allows it
    (resolve_run_mode).
    """
    engine, session_factory = create_engine_and_session_factory(config.database_url)
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(30.0)) as http:
            service = build_triage_service(
                session_factory,
                create_gmail_client(http, config),
                config,
                _agent_client(config),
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
    recorded in the state and raised. If only Claude was not available the
    rest of the pass is done, but it counts as failed: the next one reads
    again from the same point and finds the emails left in INBOX.
    """
    dry_run = resolve_run_mode(False, config).dry_run
    states = WorkerStateRepository(session_factory)
    if service is None:
        # A new Gmail client per pass reads token.json again: a new
        # authorisation works without restarting the worker.
        gmail = create_gmail_client(http, config)
        service = build_triage_service(
            session_factory, gmail, config, _agent_client(config)
        )

    started_at = now()
    state = await states.get(INBOX_TRIAGE_TASK, dry_run=dry_run)
    last = state.last_successful_run if state else None

    async def finish(
        status: WorkerRunStatus,
        *,
        error: str | None = None,
        failure: WorkerFailure | None = None,
        successful_run: datetime | None = None,
    ) -> None:
        await states.finish(
            INBOX_TRIAGE_TASK,
            dry_run=dry_run,
            at=now(),
            status=status,
            error=error,
            failure=failure,
            successful_run=successful_run,
        )

    try:
        report = await service.run_inbox(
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
            await finish(
                WorkerRunStatus.FAILED, error=_describe(exc), failure=_failure(exc)
            )
        except Exception as state_exc:  # noqa: BLE001  # e.g. the database failed
            log.warning("worker.state.not_saved", error_type=type(state_exc).__name__)
        raise
    if report.agent.unavailable:  # logged by the run: triage.agent.unavailable
        await finish(
            WorkerRunStatus.FAILED,
            error=report.agent.message,
            failure=WorkerFailure(
                WorkerFailureReason.CLAUDE_UNAVAILABLE,
                report.agent.unavailable_cause or "",
            ),
        )
        return WorkerRunStatus.FAILED
    await finish(WorkerRunStatus.SUCCEEDED, successful_run=started_at)
    return WorkerRunStatus.SUCCEEDED


def _describe(exc: Exception) -> str:
    """Unexpected errors by type only: their text could carry email data."""
    return exc.message if isinstance(exc, DomainError) else type(exc).__name__


def _failure(exc: Exception) -> WorkerFailure:
    reason = (
        WorkerFailureReason.GMAIL_UNAVAILABLE
        if isinstance(exc, GmailError)
        else WorkerFailureReason.ERROR
    )
    return WorkerFailure(reason, type(exc).__name__)
