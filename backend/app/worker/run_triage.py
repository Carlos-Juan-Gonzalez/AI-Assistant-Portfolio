"""Launch one triage run by hand (keyword rules and, if enabled, the agent).

    uv run python -m app.worker.run_triage --limit 20
    uv run python -m app.worker.run_triage --query "newer_than:7d" --label INBOX
    uv run python -m app.worker.run_triage --apply      # real run, if the
                                                       # EMAIL_TRIAGE_APPLY_* settings allow it
    uv run python -m app.worker.run_triage --reprocess  # include emails already applied

Dry run by default. The summary and one event per result are logged (channel
worker); review the results with GET /api/v1/triage/results or /dev/triage.
"""

import argparse
import asyncio
import sys

from app.core.exceptions import DomainError
from app.core.logging import CLI_AGENT_LOG_FILE, get_logger, setup_logging
from app.worker.jobs import run_email_triage

# Not __name__: it is "__main__" here, outside the worker log channel.
log = get_logger("app.worker.run_triage")


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Email triage run.")
    parser.add_argument(
        "--limit", type=int, default=20, help="maximum number of emails to PROCESS"
    )
    parser.add_argument("--query", default=None, help="Gmail search syntax")
    parser.add_argument(
        "--label",
        dest="labels",
        action="append",
        default=None,
        help="Gmail label id (repeatable; default INBOX)",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="request a real run (rules and agent stay in dry run while their "
        "EMAIL_TRIAGE_APPLY_*_ACTIONS setting is false)",
    )
    parser.add_argument(
        "--reprocess", action="store_true", help="also process emails already applied"
    )
    args = parser.parse_args()
    if args.limit < 1:
        parser.error("--limit must be at least 1")
    return args


async def _main(args: argparse.Namespace) -> None:
    try:
        report = await run_email_triage(
            limit=args.limit,
            query=args.query,
            labels=args.labels or ["INBOX"],
            dry_run=not args.apply,
            reprocess=args.reprocess,
        )
    except DomainError as exc:  # another real run in progress, Gmail down...
        log.error(
            "worker.triage.failed", error_type=type(exc).__name__, error=exc.message
        )
        sys.exit(1)
    log.info(
        "worker.triage.finished",
        batch_id=report.batch_id,
        dry_run=report.dry_run,
        dry_run_forced=report.dry_run_forced,
        **report.summary.model_dump(),
        agent=report.agent.model_dump(mode="json"),
    )


if __name__ == "__main__":
    setup_logging(agent_log_file=CLI_AGENT_LOG_FILE)
    asyncio.run(_main(_parse_args()))
