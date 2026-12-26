"""Worker passes on real PostgreSQL: state, history and the lock of real runs."""

from datetime import UTC, datetime, timedelta
from typing import Any, cast

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.main import app
from app.integrations.gmail.client import GmailClient
from app.integrations.gmail.exceptions import GmailUnavailable
from app.modules.email_processing.deps import build_triage_service
from app.modules.email_processing.exceptions import TriageAlreadyRunning
from app.modules.email_processing.models import TriageResult
from app.modules.email_processing.repository import TriageResultRepository
from app.modules.email_processing.run_lock import TriageRunLock
from app.modules.email_processing.run_mode import AGENT_SOURCES, RULE_SOURCES
from app.test.integration.conftest import ClientFactory, FakeGmailClient, with_settings
from app.worker.jobs import INBOX_TRIAGE_TASK, WINDOW_OVERLAP, run_inbox_triage
from app.worker.state import WorkerRunStatus, WorkerState, WorkerStateRepository

Sessions = async_sessionmaker[AsyncSession]
START = datetime(2026, 12, 25, 12, tzinfo=UTC)


class Worker:
    """Runs passes at a given time on the fake mailbox."""

    def __init__(self, sessions: Sessions, gmail: FakeGmailClient) -> None:
        self.sessions = sessions
        self.gmail = gmail

    async def run(self, at: datetime, *, apply: bool = True) -> WorkerRunStatus | None:
        config = with_settings(email_triage_apply_keyword_actions=apply)
        async with httpx.AsyncClient() as http:
            return await run_inbox_triage(
                self.sessions,
                http,
                config,
                now=lambda: at,
                service=build_triage_service(
                    self.sessions, cast(GmailClient, self.gmail), config
                ),
            )

    async def state(self, *, dry_run: bool = False) -> WorkerState | None:
        states = WorkerStateRepository(self.sessions)
        return await states.get(INBOX_TRIAGE_TASK, dry_run=dry_run)

    def queries(self) -> list[Any]:
        return [c["query"] for name, c in self.gmail.calls if name == "iter_messages"]


@pytest.fixture
def worker(session_factory: Sessions, gmail: FakeGmailClient) -> Worker:
    return Worker(session_factory, gmail)


async def test_state_moves_to_the_start_of_each_good_pass(worker: Worker) -> None:
    worker.gmail.add_message("m1", subject="Hola")
    assert await worker.run(START) == WorkerRunStatus.SUCCEEDED

    state = await worker.state()
    assert state and state.last_successful_run == START and state.last_error is None
    assert state.last_status == "succeeded" and state.last_finished_at == START
    assert "INBOX" not in worker.gmail.messages["m1"]["labelIds"]

    # Arrived during the first pass: the next one reads from its start.
    worker.gmail.add_message("m2", subject="Hola")
    await worker.run(START + timedelta(minutes=15))
    since = int((START - WINDOW_OVERLAP).timestamp())
    assert worker.queries() == [None, f"after:{since}"]
    assert "INBOX" not in worker.gmail.messages["m2"]["labelIds"]


async def test_failed_pass_does_not_move_the_state(worker: Worker) -> None:
    await worker.run(START)
    broken = worker.gmail.iter_messages

    def unavailable(**kwargs: Any) -> Any:
        raise GmailUnavailable("Gmail is not responding")

    worker.gmail.iter_messages = unavailable  # type: ignore[method-assign]
    later = START + timedelta(hours=1)
    with pytest.raises(GmailUnavailable):
        await worker.run(later)
    state = await worker.state()
    assert state and state.last_successful_run == START
    assert state.last_status == "failed" and state.last_started_at == later
    assert state.last_error == "Gmail is not responding"

    worker.gmail.iter_messages = broken  # type: ignore[method-assign]
    await worker.run(later + timedelta(minutes=15))
    state = await worker.state()
    assert state and state.last_status == "succeeded" and state.last_error is None


async def test_unexpected_errors_are_stored_by_type_only(
    worker: Worker,
) -> None:
    def broken(**kwargs: Any) -> Any:
        raise RuntimeError("private subject")

    worker.gmail.iter_messages = broken  # type: ignore[method-assign]
    with pytest.raises(RuntimeError):
        await worker.run(START)
    state = await worker.state()
    assert state and state.last_error == "RuntimeError"
    assert state.last_successful_run is None


async def test_one_failing_email_does_not_block_the_state(worker: Worker) -> None:
    message = worker.gmail.add_message("bad")
    message["payload"]["parts"][0]["body"]["data"] = "@@"
    assert await worker.run(START) == WorkerRunStatus.SUCCEEDED
    state = await worker.state()
    assert state and state.last_successful_run == START
    assert "INBOX" in message["labelIds"]


async def test_dry_passes_never_touch_gmail_or_the_real_state(worker: Worker) -> None:
    worker.gmail.add_message("m1")
    await worker.run(START, apply=False)
    assert worker.gmail.writes == []
    assert await worker.state() is None
    dry = await worker.state(dry_run=True)
    assert dry and dry.last_successful_run == START

    # The first real pass still goes over the whole inbox.
    await worker.run(START + timedelta(days=1))
    assert worker.queries()[-1] is None
    assert "INBOX" not in worker.gmail.messages["m1"]["labelIds"]
    dry = await worker.state(dry_run=True)
    assert dry and dry.last_successful_run == START


async def test_last_successful_run_never_goes_back(session_factory: Sessions) -> None:
    states = WorkerStateRepository(session_factory)
    await states.start("t", dry_run=False, at=START)
    for successful in (START, START - timedelta(days=1), None):
        await states.finish(
            "t",
            dry_run=False,
            at=START,
            status=WorkerRunStatus.SUCCEEDED,
            successful_run=successful,
        )
    state = await states.get("t", dry_run=False)
    assert state and state.last_successful_run == START


async def test_lock_excludes_worker_and_api_and_is_released(
    worker: Worker, make_client: ClientFactory, session_factory: Sessions
) -> None:
    config = with_settings(email_triage_apply_keyword_actions=True)
    run = "/api/v1/triage/run"
    client: AsyncClient
    async with make_client(config, application=app) as client:
        async with TriageRunLock(session_factory).hold():
            assert await worker.run(START) is None  # waits for its next turn
            assert await worker.state() is None
            busy = await client.post(run, json={"dry_run": False})
            assert busy.status_code == 409
            assert busy.json()["error"] == "TriageAlreadyRunning"
            assert (await client.post(run, json={})).status_code == 200  # dry run
            with pytest.raises(TriageAlreadyRunning):
                async with TriageRunLock(session_factory).hold():
                    pass
        assert (await client.post(run, json={"dry_run": False})).status_code == 200
    assert await worker.run(START) == WorkerRunStatus.SUCCEEDED


async def test_attempts_and_settled_emails_per_mode(session_factory: Sessions) -> None:
    repository = TriageResultRepository(session_factory)
    for gmail_id, status, dry_run in [
        ("a", "failed", False),
        ("a", "failed", False),
        ("a", "dry_run", True),
        ("b", "failed", False),
        ("b", "applied", False),
        ("c", "failed", True),
    ]:
        await repository.create(
            TriageResult(
                batch_id="b",
                gmail_id=gmail_id,
                source="none",
                status=status,
                dry_run=dry_run,
                matched_keywords=[],
                added_labels=[],
                removed_labels=[],
                labels_to_create=[],
                mark_as_read=False,
            )
        )
    dry = RULE_SOURCES | AGENT_SOURCES
    assert await repository.failed_attempts(frozenset()) == {"a": 2}
    assert await repository.failed_attempts(dry) == {"c": 1}
    ids = ["a", "b", "c"]
    assert await repository.settled_gmail_ids(ids, frozenset()) == {"b"}
    assert await repository.settled_gmail_ids(ids, dry) == {"a", "b"}
