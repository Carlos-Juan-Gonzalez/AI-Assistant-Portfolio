"""Worker passes over INBOX (TriageService.run_inbox), on an in-memory mailbox."""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import pytest
from structlog.testing import capture_logs

from app.core.config import settings
from app.integrations.gmail.client import GmailClient
from app.integrations.gmail.exceptions import (
    GmailApiError,
    GmailNotAuthorized,
    GmailUnavailable,
)
from app.modules.email_processing.exceptions import (
    TriageAlreadyRunning,
    TriageInterrupted,
)
from app.modules.email_processing.schemas import DecisionSource, TriageStatus
from app.modules.email_processing.triage_service import TriageService
from app.test.unit.fakes import (
    REVIEW,
    FakeGmail,
    FakeResultRepository,
    FakeRuleRepository,
    FakeRunLock,
    WriteForbiddenGmail,
    as_result_repository,
    as_rule_repository,
    as_run_lock,
    rule,
)

NOW = datetime(2026, 12, 25, 12, tzinfo=UTC)
LONG_AGO = NOW - timedelta(days=300)


class Mailbox(FakeGmail):
    """Fails when reading the ids in `broken`, with the given errors."""

    def __init__(self) -> None:
        super().__init__()
        self.broken: dict[str, Exception] = {}
        self.down = False

    async def get_message(self, gmail_id: str, **kwargs: Any) -> dict[str, Any]:
        await asyncio.sleep(0)
        if error := self.broken.get(gmail_id):
            raise error
        return await super().get_message(gmail_id, **kwargs)

    async def list_labels(self) -> list[dict[str, Any]]:
        if self.down:
            raise GmailUnavailable("down")
        return await super().list_labels()


def service(
    gmail: FakeGmail,
    results: FakeResultRepository,
    *,
    apply: bool = True,
    lock: FakeRunLock | None = None,
) -> TriageService:
    return TriageService(
        gmail=cast(GmailClient, gmail),
        rules=as_rule_repository(
            FakeRuleRepository([rule("invoice", "factura", id=1)])
        ),
        results=as_result_repository(results),
        lock=as_run_lock(lock or FakeRunLock()),
        config=settings.model_copy(
            update={
                "email_triage_apply_keyword_actions": apply,
                "email_triage_max_attempts": 3,
            }
        ),
    )


@pytest.fixture
def gmail() -> Mailbox:
    return Mailbox()


@pytest.fixture
def results() -> FakeResultRepository:
    return FakeResultRepository()


async def test_first_pass_empties_every_page_of_inbox(
    gmail: Mailbox, results: FakeResultRepository
) -> None:
    for n in range(250):  # three pages
        subject = "Factura" if n % 2 else "Hola"
        gmail.add(f"m{n}", subject, received=LONG_AGO + timedelta(days=n))

    report = await service(gmail, results).run_inbox(since=None)

    assert gmail.inbox() == set()
    assert len(gmail.modified) == 250  # one call per email
    assert all(add and remove == ["INBOX"] for _, add, remove in gmail.modified)
    assert report.summary.model_dump() == {
        "examined": 250,
        "processed": 250,
        "skipped": 0,
        "matched": 125,
        "no_match": 125,
        "failed": 0,
    }
    unmatched = next(row for row in results.rows if row.gmail_id == "m0")
    assert unmatched.status == TriageStatus.NEEDS_REVIEW
    assert unmatched.source == DecisionSource.NONE
    assert unmatched.added_labels == [REVIEW]


async def test_window_and_emails_moved_back_by_hand(
    gmail: Mailbox, results: FakeResultRepository
) -> None:
    gmail.add("old", "Hola", received=LONG_AGO)
    gmail.add("new", "Hola", received=NOW)
    gmail.add("overlap", "Hola", received=NOW)
    triage = service(gmail, results)

    await triage.run_inbox(since=NOW - timedelta(minutes=10))
    assert gmail.inbox() == {"old"}

    gmail.messages["overlap"]["labelIds"].append("INBOX")  # moved back by hand
    report = await triage.run_inbox(since=NOW - timedelta(minutes=10))
    assert report.skipped_gmail_ids == ["overlap"] and report.summary.processed == 0
    assert gmail.inbox() == {"old", "overlap"}


async def test_dry_pass_plans_the_same_changes_without_writing(
    results: FakeResultRepository,
) -> None:
    gmail, lock = WriteForbiddenGmail(), FakeRunLock()
    gmail.add("m1", "Factura", received=LONG_AGO)
    gmail.add("m2", "Hola", received=NOW)
    triage = service(gmail, results, apply=False, lock=lock)

    first = await triage.run_inbox(since=None)
    assert first.dry_run and first.dry_run_forced
    assert [(r.added_labels, r.removed_labels) for r in first.results] == [
        (["invoice"], ["INBOX"]),
        ([REVIEW], ["INBOX"]),
    ]
    assert (await triage.run_inbox(since=None)).summary.processed == 2
    # Later passes do not repeat what already has a dry result.
    assert (await triage.run_inbox(since=NOW)).summary.processed == 0
    assert gmail.write_attempts == [] and lock.taken == 0


async def test_failing_email_stays_and_is_retried_up_to_the_maximum(
    gmail: Mailbox, results: FakeResultRepository
) -> None:
    gmail.add("bad", "Factura", received=LONG_AGO)
    gmail.add("good", "Factura", received=NOW)
    gmail.broken["bad"] = GmailApiError(400, "broken")
    triage = service(gmail, results)

    with capture_logs() as logs:
        first = await triage.run_inbox(since=None)
        assert first.summary.failed == 1 and gmail.inbox() == {"bad"}
        # Out of the window, but still pending and in INBOX.
        await triage.run_inbox(since=NOW)
        assert not [e for e in logs if e["event"] == "triage.email.given_up"]
        await triage.run_inbox(since=NOW)
        last = await triage.run_inbox(since=NOW - timedelta(days=999))

    assert last.summary.processed == 0  # given up, even inside the window
    assert [row.status for row in results.rows].count("failed") == 3
    [warning] = [e for e in logs if e["event"] == "triage.email.given_up"]
    assert warning["gmail_id"] == "bad" and warning["attempts"] == 3
    assert gmail.inbox() == {"bad"}


async def test_retry_works_and_ignores_emails_no_longer_in_inbox(
    gmail: Mailbox, results: FakeResultRepository
) -> None:
    for id in ("fixed", "archived"):
        gmail.add(id, "Factura", received=LONG_AGO)
        gmail.broken[id] = GmailApiError(400, "broken")
    triage = service(gmail, results)
    await triage.run_inbox(since=None)

    gmail.broken.clear()
    gmail.messages["archived"]["labelIds"].remove("INBOX")
    report = await triage.run_inbox(since=NOW)

    assert [r.gmail_id for r in report.results] == ["fixed"]
    assert gmail.label_names("fixed") == {"invoice", "UNREAD"}


async def test_email_that_leaves_inbox_during_the_pass_is_not_touched(
    gmail: Mailbox, results: FakeResultRepository
) -> None:
    gmail.add("m1", "Factura")
    read = gmail.get_message

    async def moved_meanwhile(gmail_id: str, **kwargs: Any) -> dict[str, Any]:
        gmail.messages[gmail_id]["labelIds"].remove("INBOX")
        return await read(gmail_id, **kwargs)

    gmail.get_message = moved_meanwhile  # type: ignore[method-assign]
    report = await service(gmail, results).run_inbox(since=None)
    assert report.skipped_gmail_ids == ["m1"]
    assert gmail.modified == [] and results.rows == []


@pytest.mark.parametrize(
    ("error", "down"),
    [(GmailNotAuthorized("expired"), False), (GmailUnavailable("503"), True)],
)
async def test_gmail_down_stops_the_run_without_spending_attempts(
    gmail: Mailbox, results: FakeResultRepository, error: Exception, down: bool
) -> None:
    gmail.add("m1", "Factura")
    gmail.broken["m1"] = error
    gmail.down = down
    lock = FakeRunLock()
    with pytest.raises(type(error)):
        await service(gmail, results, lock=lock).run_inbox(since=None)
    assert results.rows == [] and gmail.inbox() == {"m1"} and not lock.held


async def test_one_unavailable_email_does_not_stop_the_run(
    gmail: Mailbox, results: FakeResultRepository
) -> None:
    gmail.add("m1", "Factura")
    gmail.add("m2", "Factura")
    gmail.broken["m1"] = GmailUnavailable("500")  # Gmail answers everything else
    report = await service(gmail, results).run_inbox(since=None)
    assert report.summary.failed == 1 and gmail.inbox() == {"m1"}


async def test_stop_finishes_the_emails_in_progress(
    gmail: Mailbox, results: FakeResultRepository
) -> None:
    for n in range(50):
        gmail.add(f"m{n}", "Factura")
    stop = asyncio.Event()
    read = gmail.get_message

    async def stop_meanwhile(gmail_id: str, **kwargs: Any) -> dict[str, Any]:
        stop.set()
        return await read(gmail_id, **kwargs)

    gmail.get_message = stop_meanwhile  # type: ignore[method-assign]
    with pytest.raises(TriageInterrupted) as interrupted:
        await service(gmail, results).run_inbox(since=None, stop=stop)

    done = {row.gmail_id for row in results.rows}
    assert 0 < len(done) < 50 and interrupted.value.pending == 50 - len(done)
    # What was started is complete: modified in Gmail and stored.
    assert gmail.inbox() == gmail.messages.keys() - done
    assert {row.status for row in results.rows} == {TriageStatus.APPLIED}


async def test_real_runs_exclude_each_other(
    gmail: Mailbox, results: FakeResultRepository
) -> None:
    gmail.add("m1", "Factura")
    lock = FakeRunLock()
    triage = service(gmail, results, lock=lock)
    started: list[bool] = []

    async def on_started() -> None:
        started.append(True)

    async with lock.hold():
        with pytest.raises(TriageAlreadyRunning):
            await triage.run_inbox(since=None, on_started=on_started)
        with pytest.raises(TriageAlreadyRunning):
            await triage.run(dry_run=False)
        assert (await triage.run(dry_run=True)).summary.processed == 1  # no lock
    assert started == [] and gmail.modified == []
