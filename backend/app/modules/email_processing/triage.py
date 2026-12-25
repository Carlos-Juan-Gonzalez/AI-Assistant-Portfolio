"""Email triage: keyword rules -> (classification agent) -> plan -> apply.

    pipeline = build_triage_pipeline(gmail=..., rules=snapshot, dry_run=True)
    outcome = await pipeline.triage(email, user_id="me")

1. The keyword rules (an immutable snapshot) run first; if several groups match, the
   first one by priority is the decision.
2. Otherwise, with an agent, the agent reads the email and returns a
   structured decision (category, action, mark_as_read, confidence,
   reasoning). Without an agent (keyword-only mode, the only one wired today)
   the email goes to review (`needs_review`, source `none`).
3. TriagePlanner turns the decision into a TriagePlan, reading Gmail only.
   Agent decisions with low confidence or an unknown category become "review
   label only". Every plan takes the email out of the inbox, always with a
   label (TriagePlanner._file): `keep` and `archive` both mean "label and
   archive"; spam and trash keep their own destination.
4. A PlanApplier executes the plan: GmailPlanApplier writes it to Gmail in
   one call; DryRunApplier only returns it. Which one exists is decided once,
   in build_triage_pipeline(dry_run=...): in a dry run no Gmail writer is
   built and every component only sees a ReadOnlyGmail.

Logging: each agent classification runs inside `agent_run` (channel=agent,
run_id), which also covers applying its decision; `triage.applied` (or
`triage.planned` in a dry run) records the decision and the Gmail changes.
"""

import asyncio
import time
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import ClassVar, Protocol
from uuid import uuid4

import structlog

from app.core.config import Settings, settings
from app.core.exceptions import DomainError
from app.core.logging import get_logger
from app.integrations.claude_agent.client import ClaudeAgentClient
from app.integrations.claude_agent.exceptions import ClaudeAgentError
from app.integrations.claude_agent.tracing import AgentRunStatus, agent_run
from app.integrations.gmail.client import GmailClient, ReadOnlyGmail
from app.integrations.gmail.exceptions import (
    GmailUnavailable,
    is_authorization_error,
)
from app.modules.email_processing.actions import (
    ARCHIVE,
    MARK_AS_READ,
    MOVE_TO_SPAM,
    CategoryResolver,
    GmailActions,
    GmailLabels,
    GmailWriter,
    LabelChange,
    LabelPlan,
    LabelPlanner,
    add_label,
    pending_trash,
)
from app.modules.email_processing.agent import EmailClassificationAgent
from app.modules.email_processing.classifiers.keyword import KeywordClassifier
from app.modules.email_processing.exceptions import AgentClassificationError
from app.modules.email_processing.rules.keyword_rules import KeywordRule
from app.modules.email_processing.schemas import (
    ClassificationResult,
    DecisionSource,
    ProcessingResult,
    TriageAction,
    TriageDecision,
    TriageOutcome,
    TriageStatus,
)
from app.modules.email_processing.service import EmailLike, EmailProcessingService
from app.modules.email_processing.triage_tools import build_triage_tools_server

log = get_logger(__name__)

AGENT_ID = "email-triage"


def keyword_decision(result: ProcessingResult) -> TriageDecision | None:
    """Decision from the keyword rules: the first group by priority.

    The reasoning is logged, so it says which kind of signal matched and
    where, never its value (a sender signal is the sender of the email); the
    values are in the matches stored with the result.
    """
    if not result.classifications:
        return None
    best = result.classifications[0]  # sorted by priority
    found = sorted(
        {f"{match.strength} {match.type} in {match.field}" for match in best.matches}
    )
    return TriageDecision(
        category=best.label,
        confidence=1.0,
        reasoning=f"keyword rule '{best.label}' matched: {', '.join(found)}",
        source=DecisionSource.KEYWORD,
    )


# --- Planning (reads only) ----------------------------------------------------------------


@dataclass(frozen=True)
class TriagePlan:
    gmail_id: str
    decision: TriageDecision | None
    category: str | None
    labels: LabelPlan
    review_reason: str | None = None

    @property
    def needs_review(self) -> bool:
        return self.review_reason is not None


class TriagePlanner:
    """Decision -> plan. Only reads Gmail (labels); never writes."""

    def __init__(
        self,
        *,
        categories: CategoryResolver,
        labels: LabelPlanner,
        trash_label: str,
        review_label: str,
        min_confidence: float,
    ) -> None:
        self._categories = categories
        self._labels = labels
        self._trash_label = trash_label
        self._review_label = review_label
        self._min_confidence = min_confidence

    async def plan(self, gmail_id: str, decision: TriageDecision) -> TriagePlan:
        category = await self._categories.resolve(decision.category)
        problem = self._review_reason(decision, category)
        if problem is not None:
            return await self.plan_review(
                gmail_id, problem, decision=decision, category=category
            )
        changes = [add_label(category)] if category else []
        if decision.mark_as_read:
            changes.append(MARK_AS_READ)
        changes.append(self._destination(decision.action))
        return TriagePlan(gmail_id, decision, category, await self._file(*changes))

    async def plan_review(
        self,
        gmail_id: str,
        reason: str,
        *,
        decision: TriageDecision | None = None,
        category: str | None = None,
    ) -> TriagePlan:
        """Not classified, or not reliably: only the review label."""
        return TriagePlan(
            gmail_id,
            decision,
            category,
            await self._file(add_label(self._review_label)),
            review_reason=reason,
        )

    async def _file(self, *changes: LabelChange) -> LabelPlan:
        """The inbox policy, in this single place: every triaged email leaves it.

        The callers always give a label to add, so no email is archived
        without one.
        """
        return await self._labels.plan(*changes, ARCHIVE)

    def _review_reason(
        self, decision: TriageDecision, category: str | None
    ) -> str | None:
        if decision.confidence < self._min_confidence:
            return f"confidence {decision.confidence:.2f} < {self._min_confidence:.2f}"
        if decision.category and category is None:
            return f"unknown category {decision.category!r}"
        if category is None and decision.action in (
            TriageAction.KEEP,
            TriageAction.ARCHIVE,
        ):
            return "no category"
        return None

    def _destination(self, action: TriageAction) -> LabelChange:
        match action:
            case TriageAction.KEEP | TriageAction.ARCHIVE:
                return LabelChange()  # its category label; see _file
            case TriageAction.SPAM:
                return MOVE_TO_SPAM
            case TriageAction.TRASH:
                return pending_trash(self._trash_label)


# --- Applying -----------------------------------------------------------------------------


class PlanApplier(Protocol):
    dry_run: ClassVar[bool]
    log_event: ClassVar[str]

    async def apply(self, plan: TriagePlan) -> LabelChange: ...


class GmailPlanApplier:
    """Real runs: writes the plan to Gmail."""

    dry_run: ClassVar[bool] = False
    log_event: ClassVar[str] = "triage.applied"

    def __init__(self, writer: GmailWriter) -> None:
        self._writer = writer

    async def apply(self, plan: TriagePlan) -> LabelChange:
        return await self._writer.apply(plan.gmail_id, plan.labels)


class DryRunApplier:
    """Dry runs: the plan is the result. Has no access to Gmail at all."""

    dry_run: ClassVar[bool] = True
    log_event: ClassVar[str] = "triage.planned"

    async def apply(self, plan: TriagePlan) -> LabelChange:
        return plan.labels.change


class TriageExecutor:
    """Plans a decision and hands the plan to the applier it was built with."""

    def __init__(self, planner: TriagePlanner, applier: PlanApplier) -> None:
        self._planner = planner
        self._applier = applier

    @property
    def dry_run(self) -> bool:
        return self._applier.dry_run

    async def execute(self, gmail_id: str, decision: TriageDecision) -> TriageOutcome:
        return await self._run(await self._planner.plan(gmail_id, decision))

    async def send_unmatched(self, gmail_id: str) -> TriageOutcome:
        """No rule matched and there is no agent: label for review and archive."""
        outcome = await self._run(
            await self._planner.plan_review(gmail_id, "no keyword rule matched")
        )
        log.info("triage.no_match", status=outcome.status, dry_run=self.dry_run)
        return outcome

    async def flag_for_review(self, gmail_id: str, error: str) -> TriageOutcome:
        outcome = await self._run(await self._planner.plan_review(gmail_id, error))
        log.warning(
            "triage.flagged_for_review",
            gmail_id=gmail_id,
            reason=error,
            added_labels=outcome.added_labels,
            dry_run=self.dry_run,
        )
        return outcome

    async def _run(self, plan: TriagePlan) -> TriageOutcome:
        decision = plan.decision
        try:
            change = await self._applier.apply(plan)
            error = plan.review_reason
            status = self._status(plan)
        except DomainError as exc:  # Gmail failed while writing: keep the plan
            if is_authorization_error(exc) or isinstance(exc, GmailUnavailable):
                raise  # maybe not this email's problem: the run decides
            log.exception("triage.apply.failed", gmail_id=plan.gmail_id)
            change, error, status = plan.labels.change, exc.message, TriageStatus.FAILED

        outcome = TriageOutcome(
            gmail_id=plan.gmail_id,
            status=status,
            dry_run=self.dry_run,
            decision=decision,
            category=plan.category,
            added_labels=sorted(change.add),
            removed_labels=sorted(change.remove),
            labels_to_create=sorted(plan.labels.to_create),
            error=error,
        )
        if decision is not None:
            log.info(
                self._applier.log_event,
                gmail_id=plan.gmail_id,
                source=decision.source,
                category=plan.category or decision.category,
                action=decision.action,
                mark_as_read=decision.mark_as_read,
                confidence=decision.confidence,
                reasoning=decision.reasoning,
                status=status,
                dry_run=self.dry_run,
                review_reason=plan.review_reason,
                added_labels=outcome.added_labels,
                removed_labels=outcome.removed_labels,
                labels_to_create=outcome.labels_to_create,
            )
        return outcome

    def _status(self, plan: TriagePlan) -> TriageStatus:
        if plan.needs_review:
            return TriageStatus.NEEDS_REVIEW
        return TriageStatus.DRY_RUN if self.dry_run else TriageStatus.APPLIED


# --- Pipeline -----------------------------------------------------------------------------


class EmailTriagePipeline:
    """Without `agent` (keyword-only mode), unmatched emails go to review."""

    def __init__(
        self,
        *,
        processing: EmailProcessingService,
        executor: TriageExecutor,
        agent: EmailClassificationAgent | None = None,
        concurrency: int = 3,
    ) -> None:
        self._processing = processing
        self._agent = agent
        self._executor = executor
        self._semaphore = asyncio.Semaphore(concurrency)

    @property
    def dry_run(self) -> bool:
        return self._executor.dry_run

    async def triage(self, email: EmailLike, *, user_id: str) -> TriageOutcome:
        """Classify and file one email. Failures reading/classifying are raised."""
        with structlog.contextvars.bound_contextvars(gmail_id=email.gmail_id):
            result = await self._processing.process(email)
            decision = keyword_decision(result)
            if decision is not None:
                outcome = await self._executor.execute(email.gmail_id, decision)
                return outcome.model_copy(
                    update={"classification": _best(result.classifications)}
                )
            if self._agent is None:
                return await self._executor.send_unmatched(email.gmail_id)
            async with self._semaphore:
                return await self._classify_with_agent(
                    self._agent, email.gmail_id, user_id
                )

    async def _classify_with_agent(
        self, agent: EmailClassificationAgent, gmail_id: str, user_id: str
    ) -> TriageOutcome:
        with agent_run(AGENT_ID, user_id=user_id) as run:
            try:
                decision = await agent.classify(user_id, gmail_id)
            except (AgentClassificationError, ClaudeAgentError) as exc:
                log.exception("agent.classification.failed", error=exc.message)
                run.set_status(AgentRunStatus.FAILED, error=exc.message)
                outcome = await self._executor.flag_for_review(gmail_id, exc.message)
            else:
                outcome = await self._executor.execute(gmail_id, decision)
                run.set_status(
                    AgentRunStatus.NEEDS_REVIEW
                    if outcome.needs_review
                    else AgentRunStatus.COMPLETED
                )
            return outcome.model_copy(update={"run_id": run.run_id})

    async def triage_many(
        self, emails: Iterable[EmailLike], *, user_id: str
    ) -> list[TriageOutcome]:
        """Like triage(), but one failing email does not stop the others."""
        emails = list(emails)

        async def run(email: EmailLike) -> TriageOutcome:
            try:
                return await self.triage(email, user_id=user_id)
            except Exception as exc:
                log.exception("triage.failed", gmail_id=email.gmail_id)
                return TriageOutcome(
                    gmail_id=email.gmail_id,
                    status=TriageStatus.FAILED,
                    dry_run=self.dry_run,
                    error=str(exc),
                )

        with structlog.contextvars.bound_contextvars(batch_id=uuid4().hex):
            log.info("triage.batch.started", emails=len(emails), user_id=user_id)
            start = time.perf_counter()
            # gather copies the current context into each task: batch_id included.
            outcomes = list(await asyncio.gather(*(run(email) for email in emails)))
            statuses = Counter(outcome.status.value for outcome in outcomes)
            log.info(
                "triage.batch.finished",
                duration_ms=round((time.perf_counter() - start) * 1000),
                **{f"{status}_count": count for status, count in statuses.items()},
            )
        return outcomes


def _best(
    classifications: Sequence[ClassificationResult],
) -> ClassificationResult | None:
    return classifications[0] if classifications else None


def build_triage_pipeline(
    *,
    gmail: GmailClient,
    rules: Sequence[KeywordRule],
    dry_run: bool,
    agent_client: ClaudeAgentClient | None = None,
    config: Settings = settings,
) -> EmailTriagePipeline:
    """Wire one triage run from a snapshot of the rules.

    The single place where the Gmail writer may exist: with dry_run=True it is
    not built, and planning, classification and the applier only get a
    ReadOnlyGmail. Without `agent_client` the pipeline is keyword-only.
    """
    rule_labels = tuple(rule.label for rule in rules)
    processing = EmailProcessingService([KeywordClassifier(rules)])
    labels = GmailLabels(ReadOnlyGmail(gmail))
    planner = TriagePlanner(
        categories=CategoryResolver(
            labels,
            rule_labels=lambda: rule_labels,
            internal_labels=[
                config.email_triage_trash_label,
                config.email_triage_review_label,
            ],
        ),
        labels=LabelPlanner(labels),
        trash_label=config.email_triage_trash_label,
        review_label=config.email_triage_review_label,
        min_confidence=config.email_triage_min_confidence,
    )
    applier: PlanApplier = (
        DryRunApplier() if dry_run else GmailPlanApplier(GmailWriter(gmail, labels))
    )

    agent: EmailClassificationAgent | None = None
    if agent_client is not None:
        if dry_run:
            # The agent's tools are built on GmailActions, which can write.
            raise ValueError(
                "dry runs are keyword-only: the agent is not supported yet"
            )
        actions = GmailActions(
            gmail,
            trash_label=config.email_triage_trash_label,
            review_label=config.email_triage_review_label,
            rule_labels=lambda: rule_labels,
            labels=labels,
        )
        agent = EmailClassificationAgent(
            agent_client,
            lambda gmail_id: build_triage_tools_server(
                gmail=gmail, actions=actions, processing=processing, scope={gmail_id}
            ),
            max_turns=config.email_triage_max_turns,
        )

    return EmailTriagePipeline(
        processing=processing,
        agent=agent,
        executor=TriageExecutor(planner, applier),
        concurrency=config.email_triage_concurrency,
    )
