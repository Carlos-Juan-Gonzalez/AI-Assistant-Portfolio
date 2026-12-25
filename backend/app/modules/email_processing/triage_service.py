"""Triage use case: one run over Gmail messages, whoever calls it.

Used by `POST /api/v1/triage/run`, the dev page and the worker job
(`app.worker.jobs.run_email_triage`, CLI `python -m app.worker.run_triage`).

A run:

1. Decides its mode once (resolve_run_mode): dry run unless the request asks
   for a real run AND EMAIL_TRIAGE_APPLY_KEYWORD_ACTIONS is true.
2. Loads a snapshot of the active keyword rules and builds the pipeline from
   it (keyword-only: no agent). Rule changes during the run do not affect it.
3. Reads message references from Gmail (query + labels), newest first.
   Emails that already have a real applied result are skipped unless
   `reprocess`; skipped emails are not stored and do not count towards
   `limit`, which is the maximum number of emails PROCESSED. References are
   read until `limit` emails are processed or Gmail has no more.
4. Processes each email (read, classify, plan, apply or only plan) and stores
   its triage_results row right away, so a real run that stops halfway still
   records what it wrote to Gmail.
"""

import asyncio
import time
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass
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
from app.modules.email_processing.exceptions import TriageResultNotFound
from app.modules.email_processing.models import TriageResult
from app.modules.email_processing.repository import (
    KeywordRuleRepository,
    TriageResultRepository,
)
from app.modules.email_processing.rules.keyword_rules import KeywordRule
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


class TriageService:
    def __init__(
        self,
        *,
        gmail: GmailClient,
        rules: KeywordRuleRepository,
        results: TriageResultRepository,
        config: Settings,
        pipeline_factory: PipelineFactory = build_triage_pipeline,
    ) -> None:
        self._gmail = gmail
        self._rules = rules
        self._results = results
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
        if limit < 1:
            raise ValueError("limit must be at least 1")
        mode = resolve_run_mode(dry_run, self._config)
        rules = await self._rules.list_active_rules()  # immutable snapshot
        pipeline = self._build_pipeline(rules, mode)
        # Everything this service reads goes through the read-only adapter.
        reader = ReadOnlyGmail(self._gmail)

        batch_id = uuid4().hex
        examined = 0
        skipped: list[str] = []
        rows: list[TriageResult] = []
        semaphore = asyncio.Semaphore(GMAIL_CONCURRENCY)

        with structlog.contextvars.bound_contextvars(batch_id=batch_id):
            log.info(
                "triage.run.started",
                requested_dry_run=mode.requested_dry_run,
                dry_run=mode.dry_run,
                dry_run_forced=mode.forced,
                limit=limit,
                labels=list(labels),
                has_query=bool(query),
                reprocess=reprocess,
                active_rules=len(rules),
            )
            start = time.perf_counter()

            refs = reader.iter_messages(
                query=query, label_ids=labels, page_size=REFERENCE_CHUNK_SIZE
            )
            async for chunk in _chunks(refs, REFERENCE_CHUNK_SIZE):
                applied = (
                    set()
                    if reprocess
                    else await self._results.applied_gmail_ids([r.id for r in chunk])
                )
                pending: list[GmailMessageRef] = []
                for ref in chunk:
                    if len(rows) + len(pending) >= limit:
                        break
                    examined += 1
                    if ref.id in applied:
                        skipped.append(ref.id)
                    else:
                        pending.append(ref)
                # gather keeps the order and copies the context (batch_id).
                rows.extend(
                    await asyncio.gather(
                        *(
                            self._process(pipeline, reader, ref, batch_id, semaphore)
                            for ref in pending
                        )
                    )
                )
                if len(rows) >= limit:
                    break

            summary = _summary(rows, examined=examined, skipped=len(skipped))
            log.info(
                "triage.run.finished",
                dry_run=mode.dry_run,
                duration_ms=round((time.perf_counter() - start) * 1000),
                **summary.model_dump(),
            )

        return TriageRunReport(
            batch_id=batch_id,
            requested_dry_run=mode.requested_dry_run,
            dry_run=mode.dry_run,
            dry_run_forced=mode.forced,
            summary=summary,
            skipped_gmail_ids=skipped,
            results=[TriageResultRead.model_validate(row) for row in rows],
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
        semaphore: asyncio.Semaphore,
    ) -> TriageResult:
        email: EmailCreate | None = None
        async with semaphore:
            try:
                email = await read_gmail_message(reader, ref.id)
                outcome = await pipeline.triage(email, user_id=DEFAULT_USER_ID)
            except Exception as exc:  # one email never stops the run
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


def _summary(
    rows: Sequence[TriageResult], *, examined: int, skipped: int
) -> TriageRunSummary:
    failed = sum(row.status == TriageStatus.FAILED for row in rows)
    no_match = sum(row.status == TriageStatus.NO_MATCH for row in rows)
    return TriageRunSummary(
        examined=examined,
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
