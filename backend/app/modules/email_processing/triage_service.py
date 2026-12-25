"""Triage use case: one run over Gmail messages, whoever calls it.

- `run()`: manual runs (`POST /api/v1/triage/run`, the dev page and the
  command `python -m app.worker.run_triage`), with a limit.
- `run_inbox()`: one worker pass over the new emails of INBOX, without limit
  (`python -m app.worker.main`).

A run:

1. Decides its mode once (resolve_run_mode): dry run unless the caller asks
   for a real run AND EMAIL_TRIAGE_APPLY_KEYWORD_ACTIONS is true. Real runs
   hold a lock: never two at the same time (TriageRunLock).
2. Loads a snapshot of the active keyword rules and builds the pipeline from
   it (keyword-only: no agent). Rule changes during the run do not affect it.
3. Selects the emails: every reference is read BEFORE modifying anything,
   since archiving while the pages of INBOX are read would skip emails.
4. Processes each email (read, classify, plan, apply or only plan) and stores
   its triage_results row right away, so a real run that stops halfway still
   records what it wrote to Gmail.

An email that fails is recorded and stays in INBOX. If Gmail itself is not
available (or the database fails), the run stops and raises: that is nobody's
failed attempt.
"""

import asyncio
import time
from collections.abc import (
    AsyncIterator,
    Awaitable,
    Callable,
    Collection,
    Mapping,
    Sequence,
)
from contextlib import AbstractAsyncContextManager, nullcontext
from dataclasses import dataclass, field
from datetime import datetime
from typing import TypeVar
from uuid import uuid4

import structlog

from app.core.config import Settings
from app.core.exceptions import DomainError
from app.core.logging import get_logger
from app.integrations.gmail.client import (
    GmailClient,
    GmailMessageRef,
    GmailReader,
    ReadOnlyGmail,
)
from app.integrations.gmail.exceptions import (
    GmailError,
    GmailMessageNotFound,
    GmailUnavailable,
    is_authorization_error,
)
from app.modules.email_processing.exceptions import (
    TriageInterrupted,
    TriageResultNotFound,
)
from app.modules.email_processing.models import TriageResult
from app.modules.email_processing.repository import (
    KeywordRuleRepository,
    TriageResultRepository,
)
from app.modules.email_processing.rules.keyword_rules import KeywordRule
from app.modules.email_processing.run_lock import EnsureHeld, TriageRunLock
from app.modules.email_processing.schemas import (
    DecisionSource,
    TriageOutcome,
    TriageResultFilters,
    TriageResultPage,
    TriageResultRead,
    TriageRunReport,
    TriageRunSummary,
    TriageStatus,
)
from app.modules.email_processing.triage import (
    EmailTriagePipeline,
    build_triage_pipeline,
)
from app.modules.emails.schemas import EmailCreate
from app.modules.emails.service import GMAIL_CONCURRENCY, read_gmail_message

log = get_logger(__name__)

# Gmail's "me": the mailbox of the authorised account (single user for now).
DEFAULT_USER_ID = "me"
# References read from Gmail (and checked against the history) at a time.
REFERENCE_CHUNK_SIZE = 100
INBOX_LABELS = ("INBOX",)

PipelineFactory = Callable[..., EmailTriagePipeline]
T = TypeVar("T")


@dataclass(frozen=True)
class RunMode:
    requested_dry_run: bool
    dry_run: bool

    @property
    def forced(self) -> bool:
        """A real run was requested but the setting does not allow it."""
        return self.dry_run and not self.requested_dry_run


def resolve_run_mode(requested_dry_run: bool, config: Settings) -> RunMode:
    """The single place where a run's mode is decided.

    EMAIL_TRIAGE_APPLY_KEYWORD_ACTIONS=false forces a dry run whatever the
    request says; when true, the request decides.
    """
    return RunMode(
        requested_dry_run=requested_dry_run,
        dry_run=requested_dry_run or not config.email_triage_apply_keyword_actions,
    )


@dataclass(frozen=True)
class _Selection:
    """What a run will process, decided before any change in Gmail."""

    pending: Sequence[GmailMessageRef]
    skipped: Sequence[str]  # already done
    # Worker passes: earlier failures per email, to give up after the maximum.
    attempts: Mapping[str, int] | None = None


@dataclass
class _Progress:
    rows: dict[int, TriageResult] = field(default_factory=dict)  # by position
    gone: list[str] = field(default_factory=list)  # left the label meanwhile
    error: Exception | None = None


Select = Callable[[GmailReader], Awaitable[_Selection]]


async def _nothing_to_hold() -> None:
    """Dry runs take no lock."""


class TriageService:
    def __init__(
        self,
        *,
        gmail: GmailClient,
        rules: KeywordRuleRepository,
        results: TriageResultRepository,
        lock: TriageRunLock,
        config: Settings,
        pipeline_factory: PipelineFactory = build_triage_pipeline,
    ) -> None:
        self._gmail = gmail
        self._rules = rules
        self._results = results
        self._lock = lock
        self._config = config
        self._pipeline_factory = pipeline_factory

    # --- Runs -------------------------------------------------------------------------

    async def run(
        self,
        *,
        limit: int = 20,
        query: str | None = None,
        labels: Sequence[str] = ("INBOX",),
        dry_run: bool = True,
        reprocess: bool = False,
    ) -> TriageRunReport:
        """Manual run: the newest `limit` emails that match."""
        if limit < 1:
            raise ValueError("limit must be at least 1")

        async def select(reader: GmailReader) -> _Selection:
            pending: list[GmailMessageRef] = []
            skipped: list[str] = []
            refs = reader.iter_messages(
                query=query, label_ids=labels, page_size=REFERENCE_CHUNK_SIZE
            )
            async for chunk in _chunks(refs, REFERENCE_CHUNK_SIZE):
                applied = (
                    set()
                    if reprocess
                    else await self._results.applied_gmail_ids([r.id for r in chunk])
                )
                for ref in chunk:
                    if len(pending) >= limit:
                        return _Selection(pending, skipped)
                    if ref.id in applied:
                        skipped.append(ref.id)
                    else:
                        pending.append(ref)
            return _Selection(pending, skipped)

        return await self._run(
            resolve_run_mode(dry_run, self._config),
            select,
            labels=labels,
            log_context={
                "limit": limit,
                "has_query": bool(query),
                "reprocess": reprocess,
            },
        )

    async def run_inbox(
        self,
        *,
        since: datetime | None,
        stop: asyncio.Event | None = None,
        on_started: Callable[[], Awaitable[None]] | None = None,
    ) -> TriageRunReport:
        """Worker pass: every INBOX email received after `since` (None: all of them).

        Asks for a real run; the setting decides. Emails that failed in
        earlier passes are tried again while they are in INBOX, up to
        EMAIL_TRIAGE_MAX_ATTEMPTS. `on_started` runs once the pass may start
        (lock taken). If `stop` is set, the emails in progress are finished
        and TriageInterrupted is raised if any was left.
        """
        mode = resolve_run_mode(False, self._config)

        async def select(reader: GmailReader) -> _Selection:
            query = f"after:{int(since.timestamp())}" if since else None
            refs = await _inbox_refs(reader, query)
            attempts = await self._results.failed_attempts(dry_run=mode.dry_run)
            limit = self._config.email_triage_max_attempts
            retry = {id for id, count in attempts.items() if count < limit}
            listed = {ref.id for ref in refs}
            if since is not None and retry - listed:
                # Older than the window: only if they are still in INBOX.
                refs += [
                    ref
                    for ref in await _inbox_refs(reader, None)
                    if ref.id in retry - listed
                ]
            done = attempts.keys() - retry
            # Dry runs apply nothing, so the first dry pass goes over the whole
            # inbox and only the next ones skip what already has a dry result.
            if not (mode.dry_run and since is None):
                for chunk in _slices(refs, REFERENCE_CHUNK_SIZE):
                    done |= await self._results.settled_gmail_ids(
                        [ref.id for ref in chunk], dry_run=mode.dry_run
                    )
            return _Selection(
                pending=[ref for ref in refs if ref.id not in done],
                skipped=[ref.id for ref in refs if ref.id in done],
                attempts=attempts,
            )

        return await self._run(
            mode,
            select,
            labels=INBOX_LABELS,
            stop=stop,
            on_started=on_started,
            log_context={"since": since.isoformat() if since else None},
        )

    async def _run(
        self,
        mode: RunMode,
        select: Select,
        *,
        labels: Collection[str],
        log_context: Mapping[str, object],
        stop: asyncio.Event | None = None,
        on_started: Callable[[], Awaitable[None]] | None = None,
    ) -> TriageRunReport:
        batch_id = uuid4().hex
        lock: AbstractAsyncContextManager[EnsureHeld] = (
            nullcontext(_nothing_to_hold) if mode.dry_run else self._lock.hold()
        )
        with structlog.contextvars.bound_contextvars(batch_id=batch_id):
            async with lock as ensure_held:
                if on_started is not None:
                    await on_started()
                rules = await self._rules.list_active_rules()  # immutable snapshot
                pipeline = self._build_pipeline(rules, mode)
                # Everything this service reads goes through the read-only adapter.
                reader = ReadOnlyGmail(self._gmail)
                log.info(
                    "triage.run.started",
                    requested_dry_run=mode.requested_dry_run,
                    dry_run=mode.dry_run,
                    dry_run_forced=mode.forced,
                    labels=list(labels),
                    active_rules=len(rules),
                    **log_context,
                )
                start = time.perf_counter()
                selection = await select(reader)
                progress = await self._process_all(
                    selection,
                    lambda ref: self._process(pipeline, reader, ref, batch_id, labels),
                    ensure_held=ensure_held,
                    stop=stop,
                )

            rows = [progress.rows[position] for position in sorted(progress.rows)]
            skipped = [*selection.skipped, *progress.gone]
            left = len(selection.pending) - len(rows) - len(progress.gone)
            summary = _summary(rows, skipped=len(skipped))
            log.info(
                "triage.run.finished" if not left else "triage.run.stopped",
                dry_run=mode.dry_run,
                duration_ms=round((time.perf_counter() - start) * 1000),
                left=left,
                **summary.model_dump(),
            )
            if progress.error is not None:
                raise progress.error
            if left:
                raise TriageInterrupted(processed=len(rows), pending=left)

        return TriageRunReport(
            batch_id=batch_id,
            requested_dry_run=mode.requested_dry_run,
            dry_run=mode.dry_run,
            dry_run_forced=mode.forced,
            summary=summary,
            skipped_gmail_ids=skipped,
            results=[TriageResultRead.model_validate(row) for row in rows],
        )

    async def _process_all(
        self,
        selection: _Selection,
        process: Callable[[GmailMessageRef], Awaitable[TriageResult | None]],
        *,
        ensure_held: EnsureHeld,
        stop: asyncio.Event | None,
    ) -> _Progress:
        """Several emails at a time. After an error or `stop` no email is
        started, and the ones in progress are always finished (and stored)."""
        progress = _Progress()
        queue = iter(enumerate(selection.pending))

        async def consume() -> None:
            for position, ref in queue:
                if progress.error is not None or (stop is not None and stop.is_set()):
                    return
                try:
                    await ensure_held()
                    row = await process(ref)
                except Exception as exc:  # noqa: BLE001  # stops the run, raised by _run
                    progress.error = progress.error or exc
                    return
                if row is None:
                    progress.gone.append(ref.id)
                    continue
                progress.rows[position] = row
                self._warn_if_given_up(row, selection.attempts)

        # Tasks copy the context (batch_id).
        await asyncio.gather(*(consume() for _ in range(GMAIL_CONCURRENCY)))
        return progress

    def _warn_if_given_up(
        self, row: TriageResult, attempts: Mapping[str, int] | None
    ) -> None:
        if attempts is None or row.status != TriageStatus.FAILED:
            return
        count = attempts.get(row.gmail_id, 0) + 1
        if count >= self._config.email_triage_max_attempts:
            log.warning(
                "triage.email.given_up",
                gmail_id=row.gmail_id,
                attempts=count,
                dry_run=row.dry_run,
            )

    def _build_pipeline(
        self, rules: Sequence[KeywordRule], mode: RunMode
    ) -> EmailTriagePipeline:
        # Keyword-only: no agent_client. With dry_run the factory builds no
        # Gmail writer at all.
        return self._pipeline_factory(
            gmail=self._gmail, rules=rules, dry_run=mode.dry_run, config=self._config
        )

    async def _process(
        self,
        pipeline: EmailTriagePipeline,
        reader: GmailReader,
        ref: GmailMessageRef,
        batch_id: str,
        labels: Collection[str],
    ) -> TriageResult | None:
        """The stored result; None if the email is no longer where it was listed.

        Raises only what should stop the run (Gmail or database unavailable).
        """
        email: EmailCreate | None = None
        try:
            email = await read_gmail_message(reader, ref.id)
            if not set(labels) <= set(email.label_ids):
                return None  # the user moved it meanwhile: respect it
            outcome = await pipeline.triage(email, user_id=DEFAULT_USER_ID)
        except GmailMessageNotFound:
            return None
        except Exception as exc:
            if await _gmail_is_down(reader, exc):
                raise
            log.exception("triage.failed", gmail_id=ref.id)
            outcome = TriageOutcome(
                gmail_id=ref.id,
                status=TriageStatus.FAILED,
                dry_run=pipeline.dry_run,
                error=exc.message if isinstance(exc, DomainError) else repr(exc),
            )

        row = await self._results.create(_result_row(batch_id, ref, email, outcome))
        log.info(
            "triage.result.saved",
            result_id=row.id,
            gmail_id=row.gmail_id,
            status=row.status,
            source=row.source,
            category=row.category,
            dry_run=row.dry_run,
        )
        return row

    # --- Results ------------------------------------------------------------------------

    async def get_result(self, result_id: int) -> TriageResult:
        result = await self._results.get(result_id)
        if result is None:
            raise TriageResultNotFound(result_id)
        return result

    async def search_results(
        self, filters: TriageResultFilters, *, offset: int = 0, limit: int = 50
    ) -> TriageResultPage:
        items, total = await self._results.search(filters, offset=offset, limit=limit)
        return TriageResultPage(
            items=[TriageResultRead.model_validate(item) for item in items],
            total=total,
            offset=offset,
            limit=limit,
        )


async def _chunks(items: AsyncIterator[T], size: int) -> AsyncIterator[list[T]]:
    chunk: list[T] = []
    async for item in items:
        chunk.append(item)
        if len(chunk) == size:
            yield chunk
            chunk = []
    if chunk:
        yield chunk


def _slices(items: Sequence[T], size: int) -> list[Sequence[T]]:
    return [items[start : start + size] for start in range(0, len(items), size)]


async def _inbox_refs(reader: GmailReader, query: str | None) -> list[GmailMessageRef]:
    refs = reader.iter_messages(
        query=query, label_ids=INBOX_LABELS, page_size=REFERENCE_CHUNK_SIZE
    )
    # Pages may overlap if emails arrive while they are read.
    return list({ref.id: ref async for ref in refs}.values())


async def _gmail_is_down(reader: GmailReader, exc: Exception) -> bool:
    """Is the failure Gmail's, or only of the email being processed?

    A request that exhausted its retries may be either: another read tells,
    so that one broken email cannot stop every run.
    """
    if is_authorization_error(exc):
        return True
    if not isinstance(exc, GmailUnavailable):
        return False
    try:
        await reader.list_labels()
    except GmailError:
        return True
    return False


def _summary(rows: Sequence[TriageResult], *, skipped: int) -> TriageRunSummary:
    failed = sum(row.status == TriageStatus.FAILED for row in rows)
    no_match = sum(
        row.source == DecisionSource.NONE and row.status != TriageStatus.FAILED
        for row in rows
    )
    return TriageRunSummary(
        examined=len(rows) + skipped,
        processed=len(rows),
        skipped=skipped,
        matched=len(rows) - failed - no_match,
        no_match=no_match,
        failed=failed,
    )


def _result_row(
    batch_id: str,
    ref: GmailMessageRef,
    email: EmailCreate | None,
    outcome: TriageOutcome,
) -> TriageResult:
    decision = outcome.decision
    match = outcome.classification
    return TriageResult(
        batch_id=batch_id,
        run_id=outcome.run_id,
        gmail_id=ref.id,
        thread_id=email.thread_id if email else ref.thread_id,
        sender=email.sender if email else None,
        subject=email.subject if email else None,
        email_date=email.date if email else None,
        source=(decision.source if decision else DecisionSource.NONE).value,
        status=outcome.status.value,
        dry_run=outcome.dry_run,
        category=outcome.category or (decision.category if decision else None),
        rule_group_id=match.rule_id if match else None,
        matched_keywords=[m.model_dump(mode="json") for m in match.matches]
        if match
        else [],
        score=match.score if match else None,
        action=decision.action.value if decision else None,
        mark_as_read=decision.mark_as_read if decision else False,
        confidence=decision.confidence if decision else None,
        reasoning=decision.reasoning if decision else None,
        added_labels=outcome.added_labels,
        removed_labels=outcome.removed_labels,
        labels_to_create=outcome.labels_to_create,
        error=outcome.error,
    )
