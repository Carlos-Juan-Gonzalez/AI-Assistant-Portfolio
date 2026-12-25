"""The worker loop: intervals, errors and clean stop. No real waiting."""

import asyncio

from structlog.testing import capture_logs

from app.integrations.gmail.exceptions import GmailNotAuthorized
from app.worker.main import _wait, run_loop
from app.worker.state import WorkerRunStatus

Outcome = WorkerRunStatus | None | Exception


class Passes:
    """Returns (or raises) the given outcomes, one per pass."""

    def __init__(self, *outcomes: Outcome) -> None:
        self.outcomes = list(outcomes)
        self.count = 0

    async def __call__(self) -> WorkerRunStatus | None:
        outcome = self.outcomes[self.count]
        self.count += 1
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


async def test_errors_do_not_end_the_loop_and_it_stops_between_passes() -> None:
    stop = asyncio.Event()
    waits: list[float] = []

    async def wait(event: asyncio.Event, seconds: float) -> None:
        waits.append(seconds)
        if len(waits) == 4:
            event.set()  # SIGTERM while waiting

    passes = Passes(
        GmailNotAuthorized("run authorize"),
        RuntimeError("private text"),
        None,
        WorkerRunStatus.SUCCEEDED,
    )
    with capture_logs() as logs:
        assert await run_loop(passes, stop=stop, interval_seconds=900, wait=wait)

    assert passes.count == 4 and waits == [900] * 4
    expected, unexpected = [e for e in logs if e["event"] == "worker.pass.failed"]
    assert expected["error"] == "run authorize" and "exc_info" not in expected
    assert unexpected["exc_info"] is True and "error" not in unexpected


async def test_once_reports_the_result_of_its_only_pass() -> None:
    for outcome, succeeded in [
        (WorkerRunStatus.SUCCEEDED, True),
        (WorkerRunStatus.INTERRUPTED, False),
        (None, False),
        (RuntimeError(), False),
    ]:
        passes = Passes(outcome)
        result = await run_loop(
            passes, stop=asyncio.Event(), interval_seconds=900, once=True
        )
        assert result is succeeded and passes.count == 1


async def test_stop_during_a_pass_ends_the_loop_without_waiting() -> None:
    stop = asyncio.Event()

    async def run_pass() -> WorkerRunStatus:
        stop.set()
        return WorkerRunStatus.INTERRUPTED

    assert not await run_loop(run_pass, stop=stop, interval_seconds=900)


async def test_wait_ends_with_the_time_or_the_stop() -> None:
    stop = asyncio.Event()
    await _wait(stop, 0)
    stop.set()
    await asyncio.wait_for(_wait(stop, 900), timeout=5)
