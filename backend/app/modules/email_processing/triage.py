"""Email triage: keyword rules -> classification agent -> Gmail actions.

    pipeline = build_triage_pipeline(gmail=..., agent_client=..., rule_store=...)
    outcomes = await pipeline.triage_many(emails, user_id="me")

1. The keyword rules run first; if any matches, its label is applied directly.
2. Otherwise the agent reads the email and returns a structured decision
   (category, action, mark_as_read, confidence, reasoning).
3. TriageExecutor applies the decision in one Gmail call. Agent decisions with
   low confidence or an unknown category are not applied: the email only gets
   the review label so the user can decide.

Logging: each agent classification runs inside `agent_run` (channel=agent,
run_id), which also covers applying its decision; `triage.applied` records the
decision (source, category, action, confidence, reasoning) and the Gmail
changes. A `triage_many` call binds a batch_id shared by all its emails.
"""

import asyncio
import time
from collections import Counter
from collections.abc import Iterable
from uuid import uuid4

import structlog

from app.core.config import Settings, settings
from app.core.logging import get_logger
from app.integrations.claude_agent.client import ClaudeAgentClient
from app.integrations.claude_agent.exceptions import ClaudeAgentError
from app.integrations.claude_agent.tracing import AgentRunStatus, agent_run
from app.integrations.gmail.client import GmailClient
from app.modules.email_processing.actions import (
    ARCHIVE,
    MARK_AS_READ,
    MOVE_TO_SPAM,
    GmailActions,
    LabelChange,
)
from app.modules.email_processing.agent import EmailClassificationAgent
from app.modules.email_processing.classifiers.keyword import KeywordClassifier
from app.modules.email_processing.exceptions import AgentClassificationError
from app.modules.email_processing.rules.store import KeywordRuleStore
from app.modules.email_processing.schemas import (
    DecisionSource,
    ProcessingResult,
    TriageAction,
    TriageDecision,
    TriageOutcome,
)
from app.modules.email_processing.service import EmailLike, EmailProcessingService
from app.modules.email_processing.triage_tools import build_triage_tools_server

log = get_logger(__name__)

AGENT_ID = "email-triage"


def keyword_decision(result: ProcessingResult) -> TriageDecision | None:
    """Decision from the keyword rules: best-scoring label, left in the inbox."""
    if not result.classifications:
        return None
    best = result.classifications[0]  # sorted by score, highest first
    keywords = sorted({match.keyword for match in best.matches})
    return TriageDecision(
        category=best.label,
        confidence=1.0,
        reasoning=f"keyword rule '{best.label}' matched: {', '.join(keywords)}",
        source=DecisionSource.KEYWORD,
    )


class TriageExecutor:
    def __init__(self, actions: GmailActions, *, min_confidence: float) -> None:
        self._actions = actions
        self._min_confidence = min_confidence

    async def execute(self, gmail_id: str, decision: TriageDecision) -> TriageOutcome:
        category = await self._actions.resolve_category(decision.category)
        problem = self._review_reason(decision, category)

        if problem is not None:
            change = await self._actions.apply(gmail_id, self._actions.review())
        else:
            changes = [self._actions.label(category)] if category else []
            if decision.mark_as_read:
                changes.append(MARK_AS_READ)
            changes.append(self._placement(decision.action))
            change = await self._actions.apply(gmail_id, *changes)

        outcome = TriageOutcome(
            gmail_id=gmail_id,
            decision=decision,
            added_labels=sorted(change.add),
            removed_labels=sorted(change.remove),
            needs_review=problem is not None,
            error=problem,
        )
        log.info(
            "triage.applied",
            gmail_id=gmail_id,
            source=decision.source,
            category=category or decision.category,
            action=decision.action,
            mark_as_read=decision.mark_as_read,
            confidence=decision.confidence,
            reasoning=decision.reasoning,
            needs_review=outcome.needs_review,
            review_reason=problem,
            added_labels=outcome.added_labels,
            removed_labels=outcome.removed_labels,
        )
        return outcome

    async def flag_for_review(self, gmail_id: str, error: str) -> TriageOutcome:
        """The email could not be classified: only the review label."""
        change = await self._actions.apply(gmail_id, self._actions.review())
        log.warning(
            "triage.flagged_for_review",
            gmail_id=gmail_id,
            reason=error,
            added_labels=sorted(change.add),
        )
        return TriageOutcome(
            gmail_id=gmail_id,
            added_labels=sorted(change.add),
            needs_review=True,
            error=error,
        )

    def _review_reason(
        self, decision: TriageDecision, category: str | None
    ) -> str | None:
        if decision.confidence < self._min_confidence:
            return f"confidence {decision.confidence:.2f} < {self._min_confidence:.2f}"
        if decision.category and category is None:
            return f"unknown category {decision.category!r}"
        if category is None and decision.action == TriageAction.KEEP:
            return "no category and no action"
        return None

    def _placement(self, action: TriageAction) -> LabelChange:
        match action:
            case TriageAction.KEEP:
                return LabelChange()
            case TriageAction.ARCHIVE:
                return ARCHIVE
            case TriageAction.SPAM:
                return MOVE_TO_SPAM
            case TriageAction.TRASH:
                return self._actions.trash()


class EmailTriagePipeline:
    def __init__(
        self,
        *,
        processing: EmailProcessingService,
        agent: EmailClassificationAgent,
        executor: TriageExecutor,
        concurrency: int = 3,
    ) -> None:
        self._processing = processing
        self._agent = agent
        self._executor = executor
        self._semaphore = asyncio.Semaphore(concurrency)

    async def triage(self, email: EmailLike, *, user_id: str) -> TriageOutcome:
        """Classify and file one email. Gmail errors while applying are raised."""
        with structlog.contextvars.bound_contextvars(gmail_id=email.gmail_id):
            decision = keyword_decision(await self._processing.process(email))
            if decision is not None:
                return await self._executor.execute(email.gmail_id, decision)
            async with self._semaphore:
                return await self._classify_with_agent(email.gmail_id, user_id)

    async def _classify_with_agent(self, gmail_id: str, user_id: str) -> TriageOutcome:
        with agent_run(AGENT_ID, user_id=user_id) as run:
            try:
                decision = await self._agent.classify(user_id, gmail_id)
            except (AgentClassificationError, ClaudeAgentError) as exc:
                log.exception("agent.classification.failed", error=exc.message)
                run.set_status(AgentRunStatus.FAILED, error=exc.message)
                return await self._executor.flag_for_review(gmail_id, exc.message)

            outcome = await self._executor.execute(gmail_id, decision)
            run.set_status(
                AgentRunStatus.NEEDS_REVIEW
                if outcome.needs_review
                else AgentRunStatus.COMPLETED
            )
            return outcome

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
                return TriageOutcome(gmail_id=email.gmail_id, error=str(exc))

        with structlog.contextvars.bound_contextvars(batch_id=uuid4().hex):
            log.info("triage.batch.started", emails=len(emails), user_id=user_id)
            start = time.perf_counter()
            # gather copies the current context into each task: batch_id included.
            outcomes = list(await asyncio.gather(*(run(email) for email in emails)))
            statuses = Counter(_status(outcome) for outcome in outcomes)
            log.info(
                "triage.batch.finished",
                duration_ms=round((time.perf_counter() - start) * 1000),
                **{f"{status}_count": count for status, count in statuses.items()},
            )
        return outcomes


def _status(outcome: TriageOutcome) -> str:
    if outcome.needs_review:
        return "needs_review"
    return "failed" if outcome.error else "applied"


def build_triage_pipeline(
    *,
    gmail: GmailClient,
    agent_client: ClaudeAgentClient,
    rule_store: KeywordRuleStore,
    config: Settings = settings,
) -> EmailTriagePipeline:
    """Wire everything with the same rule store the keyword rules service uses."""
    processing = EmailProcessingService([KeywordClassifier(rule_store)])
    actions = GmailActions(
        gmail,
        trash_label=config.email_triage_trash_label,
        review_label=config.email_triage_review_label,
        rule_labels=lambda: [rule.label for rule in rule_store.list()],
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
        executor=TriageExecutor(
            actions, min_confidence=config.email_triage_min_confidence
        ),
        concurrency=config.email_triage_concurrency,
    )
