"""Worker process: triages the new emails of INBOX periodically.

    python -m app.worker.main           # loop, WORKER_TRIAGE_INTERVAL_MINUTES
    python -m app.worker.main --once    # a single pass; exit code 1 if it fails

It asks for real runs, but what each origin does in Gmail depends on its
setting: EMAIL_TRIAGE_APPLY_KEYWORD_ACTIONS (rules) and
EMAIL_TRIAGE_APPLY_AGENT_ACTIONS (agent, if it is enabled). A failed pass is logged and tried again after the
interval. SIGTERM and SIGINT finish the emails in progress and close cleanly.
It does not run migrations.
"""

import argparse
import asyncio
import signal
import sys
from collections.abc import Awaitable, Callable

import httpx

from app.core.config import Settings, settings
from app.core.exceptions import DomainError
from app.core.logging import WORKER_AGENT_LOG_FILE, get_logger, setup_logging
from app.db.session import create_engine_and_session_factory
from app.worker.jobs import run_inbox_triage
from app.worker.state import WorkerRunStatus

# Not __name__: it is "__main__" here, outside the worker log channel.
log = get_logger("app.worker.main")

Pass = Callable[[], Awaitable[WorkerRunStatus | None]]


async def _wait(stop: asyncio.Event, seconds: float) -> None:
    """Until `stop` is set or the time is up."""
    try:
        await asyncio.wait_for(stop.wait(), timeout=seconds)
    except TimeoutError:
        pass


async def _run_pass(run_pass: Pass) -> bool:
    try:
        status = await run_pass()
    except DomainError as exc:  # expected: Gmail down, expired authorisation...
        log.error(
            "worker.pass.failed", error_type=type(exc).__name__, error=exc.message
        )
        return False
    except Exception as exc:
        log.exception("worker.pass.failed", error_type=type(exc).__name__)
        return False
    log.info("worker.pass.finished", status=status or "skipped")
    return status == WorkerRunStatus.SUCCEEDED


async def run_loop(
    run_pass: Pass,
    *,
    stop: asyncio.Event,
    interval_seconds: float,
    once: bool = False,
    wait: Callable[[asyncio.Event, float], Awaitable[None]] = _wait,
) -> bool:
    """Whether the last pass succeeded. No error of a pass ends the loop."""
    while True:
        succeeded = await _run_pass(run_pass)
        if once or stop.is_set():
            return succeeded
        await wait(stop, interval_seconds)
        if stop.is_set():
            return succeeded


def _stop_on_signals(stop: asyncio.Event) -> None:
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(signum, stop.set)
        except NotImplementedError:  # Windows
            signal.signal(signum, lambda *_: loop.call_soon_threadsafe(stop.set))


async def run_worker(config: Settings = settings, *, once: bool = False) -> bool:
    stop = asyncio.Event()
    _stop_on_signals(stop)
    log.info(
        "worker.started",
        once=once,
        interval_minutes=config.worker_triage_interval_minutes,
        triage_applies_to_gmail=config.email_triage_apply_keyword_actions,
        triage_agent_enabled=config.email_triage_agent_enabled,
        triage_agent_applies_to_gmail=config.email_triage_apply_agent_actions,
    )
    engine, session_factory = create_engine_and_session_factory(config.database_url)
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(30.0)) as http:
            return await run_loop(
                lambda: run_inbox_triage(session_factory, http, config, stop=stop),
                stop=stop,
                interval_seconds=config.worker_triage_interval_minutes * 60,
                once=once,
            )
    finally:
        await engine.dispose()
        log.info("worker.stopped")


def main() -> None:
    parser = argparse.ArgumentParser(description="Email triage worker.")
    parser.add_argument("--once", action="store_true", help="a single pass, then exit")
    args = parser.parse_args()
    setup_logging(agent_log_file=WORKER_AGENT_LOG_FILE)
    succeeded = asyncio.run(run_worker(once=args.once))
    if args.once and not succeeded:
        sys.exit(1)


if __name__ == "__main__":
    main()
