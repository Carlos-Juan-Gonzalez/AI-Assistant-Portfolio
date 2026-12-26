"""Email triage: keyword rules -> guardrails -> agent -> plan -> apply.

    pipeline = build_triage_pipeline(gmail=..., rules=snapshot, mode=...)
    outcome = await pipeline.triage(email, user_id="me")

1. The keyword rules (an immutable snapshot) run first; if several groups match, the
   first one by priority is the decision.
2. Without an agent (EMAIL_TRIAGE_AGENT_ENABLED=false) the rest goes to
   review (`needs_review`, source `none`).
3. With an agent, the guardrails inspect the email first: any signal sends it
   to quarantine and the agent is never called.
4. The agent reads the email and returns a structured decision, or a question
   for the user. There is a maximum of calls per run (the emails above it go
   to review), and if Claude is not available it is not called again.
5. TriagePlanner turns the decision into a TriagePlan, reading Gmail only.
   What the agent does not settle (it asks, low confidence, unknown category,
   suspected manipulation, action that needs approval) becomes "review label
   only" plus a PendingQuestion. Every plan takes the email out of the inbox,
   always with a label (TriagePlanner._file).
6. A PlanApplier executes the plan: GmailPlanApplier writes it to Gmail in
   one call; DryRunApplier only returns it. There is one executor for the
   rules and another for the agent path; which applier each one gets is decided
   once, in _Wiring.executor. If both are in dry run no Gmail writer is built, and
   every component only sees a ReadOnlyGmail.

Logging: each agent classification runs inside `agent_run` (channel=agent,
run_id), which also covers applying its decision; `triage.applied` (or
`triage.planned` in a dry run) records the decision and the Gmail changes. The
texts written by the agent are stored, never logged: they may echo the email.
"""

import asyncio
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from typing import ClassVar, Protocol

import structlog

from app.core.config import Settings, settings
from app.core.exceptions import DomainError
from app.core.logging import get_logger
from app.integrations.claude_agent.client import ClaudeAgentClient
from app.integrations.claude_agent.exceptions import ClaudeAgentUnavailable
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
    GmailLabels,
    GmailWriter,
    LabelChange,
    LabelPlan,
    LabelPlanner,
    add_label,
    pending_trash,
    remove_label,
)
from app.modules.email_processing.agent import EmailClassificationAgent
from app.modules.email_processing.classifiers.keyword import KeywordClassifier
from app.modules.email_processing.exceptions import (
    AgentClassificationError,
    UnknownCategory,
)
from app.modules.email_processing.guardrails.base import Guardrail
from app.modules.email_processing.guardrails.injection import PromptInjectionGuardrail
from app.modules.email_processing.rules.keyword_rules import KeywordRule
from app.modules.email_processing.run_mode import RunMode
from app.modules.email_processing.schemas import (
    AgentVerdict,
    AskReason,
    ClassificationResult,
    DecisionSource,
    GuardrailSignal,
    PendingQuestion,
    PendingReason,
    ProcessingResult,
    Suggestion,
    TriageAction,
    TriageDecision,
    TriageOutcome,
    TriageStatus,
)
from app.modules.email_processing.service import EmailLike, EmailProcessingService
from app.modules.email_processing.triage_tools import (
    SingleEmail,
    build_read_tools_server,
)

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
    source: DecisionSource
    decision: TriageDecision | None
    category: str | None
    labels: LabelPlan
    review_reason: str | None = None
    pending: PendingQuestion | None = None  # only with review_reason
    guardrail_signals: tuple[GuardrailSignal, ...] = ()

    @property
    def needs_review(self) -> bool:
        return self.review_reason is not None


def _names(suggestion: Suggestion) -> str:
    category = f"«{suggestion.category}» y " if suggestion.category else ""
    return f"{category}acción «{suggestion.action}»"


# Shown to the user (in Spanish, as the agent's own questions).
_QUESTIONS = {
    PendingReason.UNCERTAIN: "El agente no sabe dónde va este email. ¿Cómo lo archivo?",
    PendingReason.LOW_CONFIDENCE: "El agente no está seguro. ¿Cómo archivo este email?",
    PendingReason.UNKNOWN_CATEGORY: "Ninguna categoría disponible encaja. ¿Cómo lo archivo?",
    PendingReason.MANIPULATION_SUSPECTED: "Este email parece intentar manipular al "
    "agente. Revísalo con cuidado: ¿cómo lo archivo?",
}


class TriagePlanner:
    """Decision -> plan. Only reads Gmail (labels); never writes."""

    def __init__(
        self,
        *,
        categories: CategoryResolver,
        user_categories: CategoryResolver,
        labels: LabelPlanner,
        trash_label: str,
        review_label: str,
        quarantine_label: str,
        min_confidence: float,
        approval_actions: Collection[str] = (),
    ) -> None:
        self._categories = categories
        self._user_categories = user_categories  # what the user may choose
        self._labels = labels
        self._trash_label = trash_label
        self._review_label = review_label
        self._quarantine_label = quarantine_label
        self._min_confidence = min_confidence
        self._approval_actions = frozenset(approval_actions)

    async def plan(self, gmail_id: str, decision: TriageDecision) -> TriagePlan:
        category = await self._categories.resolve(decision.category)
        if decision.source == DecisionSource.AGENT and (
            problem := self._pending_reason(decision, category)
        ):
            reason, detail = problem
            return TriagePlan(
                gmail_id,
                decision.source,
                decision,
                category,
                await self._file(add_label(self._review_label)),
                review_reason=detail,
                pending=await self._question(reason, decision, category),
            )
        return TriagePlan(
            gmail_id,
            decision.source,
            decision,
            category,
            await self._file(*self._changes(decision, category)),
        )

    async def plan_answer(self, gmail_id: str, decision: TriageDecision) -> TriagePlan:
        """The user's answer to a pending decision: applied as it is, and the
        review label is removed. Raises UnknownCategory."""
        category = await self._user_categories.resolve(decision.category)
        if decision.category and category is None:
            raise UnknownCategory(decision.category)
        return TriagePlan(
            gmail_id,
            decision.source,
            decision,
            category,
            await self._file(
                *self._changes(decision, category), remove_label(self._review_label)
            ),
        )

    async def plan_review(self, gmail_id: str, reason: str) -> TriagePlan:
        """Nobody classified it: only the review label."""
        return TriagePlan(
            gmail_id,
            DecisionSource.NONE,
            None,
            None,
            await self._file(add_label(self._review_label)),
            review_reason=reason,
        )

    async def plan_quarantine(
        self, gmail_id: str, signals: Sequence[GuardrailSignal]
    ) -> TriagePlan:
        return TriagePlan(
            gmail_id,
            DecisionSource.GUARDRAIL,
            None,
            None,
            await self._file(add_label(self._quarantine_label)),
            guardrail_signals=tuple(signals),
        )

    async def _file(self, *changes: LabelChange) -> LabelPlan:
        """The inbox policy, in this single place: every triaged email leaves it.

        The callers always give a label to add, so no email is archived
        without one.
        """
        return await self._labels.plan(*changes, ARCHIVE)

    def _changes(
        self, decision: TriageDecision, category: str | None
    ) -> list[LabelChange]:
        changes = [add_label(category)] if category else []
        if decision.mark_as_read:
            changes.append(MARK_AS_READ)
        changes.append(self._destination(decision.action))
        return changes

    def _pending_reason(
        self, decision: TriageDecision, category: str | None
    ) -> tuple[PendingReason, str] | None:
        """Why the user must decide, if so. Manipulation goes first: the rest of
        that output (category, confidence) cannot be trusted."""
        if decision.ask_reason == AskReason.MANIPULATION_SUSPECTED:
            return PendingReason.MANIPULATION_SUSPECTED, "manipulation suspected"
        if decision.outcome == AgentVerdict.ASK_USER:
            return PendingReason.UNCERTAIN, "the agent asks the user"
        if decision.confidence < self._min_confidence:
            return (
                PendingReason.LOW_CONFIDENCE,
                f"confidence {decision.confidence:.2f} < {self._min_confidence:.2f}",
            )
        if decision.category and category is None:
            return (
                PendingReason.UNKNOWN_CATEGORY,
                f"unknown category {decision.category!r}",
            )
        if category is None and decision.action in (
            TriageAction.KEEP,
            TriageAction.ARCHIVE,
        ):
            return PendingReason.UNKNOWN_CATEGORY, "no category"
        if decision.action in self._approval_actions:
            return (
                PendingReason.APPROVAL_REQUIRED,
                f"action {decision.action} needs the user's approval",
            )
        return None

    async def _question(
        self, reason: PendingReason, decision: TriageDecision, category: str | None
    ) -> PendingQuestion:
        if reason == PendingReason.MANIPULATION_SUSPECTED:
            # Nothing the email may have dictated: a fixed text, no suggestions.
            return PendingQuestion(reason=reason, question=_QUESTIONS[reason])
        proposed = Suggestion(category=category, action=decision.action)
        candidates = list(decision.suggestions)
        if reason in (PendingReason.APPROVAL_REQUIRED, PendingReason.LOW_CONFIDENCE):
            candidates.insert(0, proposed)
        suggestions: list[Suggestion] = []
        for candidate in candidates:
            name = await self._categories.resolve(candidate.category)
            known = Suggestion(category=name, action=candidate.action)
            # Only answers that would be accepted.
            if (candidate.category and name is None) or (
                name is None
                and candidate.action in (TriageAction.KEEP, TriageAction.ARCHIVE)
            ):
                continue
            if known not in suggestions:
                suggestions.append(known)
        if reason == PendingReason.APPROVAL_REQUIRED:
            question = f"El agente propone {_names(proposed)}. ¿Lo apruebas?"
        elif reason == PendingReason.UNCERTAIN and decision.question:
            question = decision.question
        else:
            question = _QUESTIONS[reason]
        return PendingQuestion(
            reason=reason, question=question, suggestions=suggestions
        )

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

    async def execute_answer(
        self, gmail_id: str, decision: TriageDecision
    ) -> TriageOutcome:
        """The user's answer to a pending decision."""
        return await self._run(await self._planner.plan_answer(gmail_id, decision))

    async def send_unmatched(
        self, gmail_id: str, reason: str = "no keyword rule matched"
    ) -> TriageOutcome:
        """No rule matched and the agent does not run: label for review and archive."""
        outcome = await self._run(await self._planner.plan_review(gmail_id, reason))
        log.info(
            "triage.no_match",
            reason=reason,
            status=outcome.status,
            dry_run=self.dry_run,
        )
        return outcome

    async def quarantine(
        self, gmail_id: str, signals: Sequence[GuardrailSignal]
    ) -> TriageOutcome:
        outcome = await self._run(
            await self._planner.plan_quarantine(gmail_id, signals)
        )
        log.warning(
            "triage.quarantined",
            gmail_id=gmail_id,
            signals=[s.model_dump(mode="json") for s in signals],
            status=outcome.status,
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
            source=plan.source,
            dry_run=self.dry_run,
            decision=decision,
            pending=plan.pending if status == TriageStatus.NEEDS_REVIEW else None,
            guardrail_signals=list(plan.guardrail_signals),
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
                category=plan.category,
                action=decision.action,
                mark_as_read=decision.mark_as_read,
                confidence=decision.confidence,
                # Texts of the agent (and unknown categories) are only stored.
                reasoning=decision.reasoning
                if decision.source == DecisionSource.KEYWORD
                else None,
                status=status,
                dry_run=self.dry_run,
                pending_reason=plan.pending.reason if plan.pending else None,
                added_labels=outcome.added_labels,
                removed_labels=outcome.removed_labels,
                labels_to_create=outcome.labels_to_create,
            )
        return outcome

    def _status(self, plan: TriagePlan) -> TriageStatus:
        if plan.guardrail_signals:
            return TriageStatus.QUARANTINED
        if plan.needs_review:
            return TriageStatus.NEEDS_REVIEW
        return TriageStatus.DRY_RUN if self.dry_run else TriageStatus.APPLIED


# --- Pipeline -----------------------------------------------------------------------------


@dataclass
class AgentUsage:
    """The agent in one run: calls left and whether Claude is available."""

    max_calls: int
    calls: int = 0
    over_limit: int = 0
    failure: ClaudeAgentUnavailable | None = None

    def take_call(self) -> bool:
        if self.calls >= self.max_calls:
            self.over_limit += 1
            return False
        self.calls += 1
        return True


@dataclass(frozen=True)
class AgentPath:
    """What happens to the emails no rule matches when the agent is enabled."""

    agent: EmailClassificationAgent
    guardrails: Sequence[Guardrail]
    executor: TriageExecutor
    usage: AgentUsage
    concurrency: int = 3
    semaphore: asyncio.Semaphore = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "semaphore", asyncio.Semaphore(self.concurrency))


class EmailTriagePipeline:
    """One run. Without `agent_path`, unmatched emails go to review."""

    def __init__(
        self,
        *,
        processing: EmailProcessingService,
        rules_executor: TriageExecutor,
        agent_path: AgentPath | None = None,
    ) -> None:
        self._processing = processing
        self._rules_executor = rules_executor
        self._agent_path = agent_path

    @property
    def rules_dry_run(self) -> bool:
        return self._rules_executor.dry_run

    @property
    def agent_usage(self) -> AgentUsage | None:
        return self._agent_path.usage if self._agent_path else None

    async def triage(self, email: EmailLike, *, user_id: str) -> TriageOutcome:
        """Classify and file one email. Failures reading it are raised, and so is
        ClaudeAgentUnavailable: then nothing was decided about this email."""
        gmail_id = email.gmail_id
        with structlog.contextvars.bound_contextvars(gmail_id=gmail_id):
            result = await self._processing.process(email)
            decision = keyword_decision(result)
            if decision is not None:
                outcome = await self._rules_executor.execute(gmail_id, decision)
                return outcome.model_copy(
                    update={"classification": _best(result.classifications)}
                )
            path = self._agent_path
            if path is None:
                return await self._rules_executor.send_unmatched(gmail_id)

            # Before anything about the agent, also when it cannot be called.
            signals = [
                signal
                for guardrail in path.guardrails
                for signal in await guardrail.inspect(email)
            ]
            if signals:
                return await path.executor.quarantine(gmail_id, signals)
            async with path.semaphore:
                if path.usage.failure is not None:
                    raise path.usage.failure
                if path.usage.take_call():
                    return await self._classify_with_agent(path, email, user_id)
                if path.usage.over_limit == 1:  # once per run
                    log.warning(
                        "triage.agent.limit_reached", limit=path.usage.max_calls
                    )
            return await self._rules_executor.send_unmatched(
                gmail_id, "no agent calls left in this run"
            )

    async def _classify_with_agent(
        self, path: AgentPath, email: EmailLike, user_id: str
    ) -> TriageOutcome:
        gmail_id = email.gmail_id
        with agent_run(AGENT_ID, user_id=user_id) as run:
            try:
                decision = await path.agent.classify(user_id, email)
            except ClaudeAgentUnavailable as exc:
                path.usage.failure = path.usage.failure or exc  # first cause wins
                raise
            except AgentClassificationError as exc:
                # Only this email: it stays in INBOX and is tried again.
                log.exception("agent.classification.failed", error=exc.message)
                run.set_status(AgentRunStatus.FAILED, error=exc.message)
                return TriageOutcome(
                    gmail_id=gmail_id,
                    status=TriageStatus.FAILED,
                    source=DecisionSource.AGENT,
                    dry_run=path.executor.dry_run,
                    error=exc.message,
                    run_id=run.run_id,
                )
            if decision.ask_reason == AskReason.MANIPULATION_SUSPECTED:
                log.warning("agent.manipulation_suspected", gmail_id=gmail_id)
            outcome = await path.executor.execute(gmail_id, decision)
            run.set_status(
                {
                    TriageStatus.NEEDS_REVIEW: AgentRunStatus.NEEDS_REVIEW,
                    TriageStatus.FAILED: AgentRunStatus.FAILED,
                }.get(outcome.status, AgentRunStatus.COMPLETED)
            )
            return outcome.model_copy(update={"run_id": run.run_id})


def _best(
    classifications: Sequence[ClassificationResult],
) -> ClassificationResult | None:
    return classifications[0] if classifications else None


# --- Wiring ---------------------------------------------------------------------------------


class _Wiring:
    """Shared by the runs and the user's answers, so both plan and apply alike."""

    def __init__(
        self, gmail: GmailClient, rules: Sequence[KeywordRule], config: Settings
    ) -> None:
        self._gmail = gmail
        self._labels = GmailLabels(ReadOnlyGmail(gmail))
        names = (
            *(rule.label for rule in rules),
            *config.email_triage_agent_extra_categories,
        )
        internal = config.email_triage_internal_labels
        self.categories = CategoryResolver(
            self._labels,
            rule_labels=lambda: names,
            internal_labels=internal,
            user_labels=False,
        )
        self.planner = TriagePlanner(
            categories=self.categories,
            user_categories=CategoryResolver(
                self._labels, rule_labels=lambda: names, internal_labels=internal
            ),
            labels=LabelPlanner(self._labels),
            trash_label=config.email_triage_trash_label,
            review_label=config.email_triage_review_label,
            quarantine_label=config.email_triage_quarantine_label,
            min_confidence=config.email_triage_min_confidence,
            approval_actions=config.email_triage_actions_requiring_approval,
        )

    def executor(self, *, dry_run: bool) -> TriageExecutor:
        """The single place where a Gmail writer may exist: never in a dry run."""
        applier: PlanApplier = (
            DryRunApplier()
            if dry_run
            else GmailPlanApplier(GmailWriter(self._gmail, self._labels))
        )
        return TriageExecutor(self.planner, applier)


def build_triage_pipeline(
    *,
    gmail: GmailClient,
    rules: Sequence[KeywordRule],
    mode: RunMode,
    agent_client: ClaudeAgentClient | None = None,
    config: Settings = settings,
) -> EmailTriagePipeline:
    """Wire one triage run from a snapshot of the rules.

    Each origin gets its own executor, real or dry (see _Wiring.executor). The
    agent, its tools and the guardrails never get a Gmail client.
    """
    wiring = _Wiring(gmail, rules, config)
    processing = EmailProcessingService([KeywordClassifier(rules)])
    agent_path: AgentPath | None = None
    if mode.agent_enabled:
        if agent_client is None:
            raise ValueError("the triage agent is enabled but there is no client")
        names = [rule.label for rule in rules]
        agent = EmailClassificationAgent(
            agent_client,
            lambda email: build_read_tools_server(
                emails=SingleEmail(email),
                categories=wiring.categories.available,
                processing=processing,
            ),
            categories=list(
                dict.fromkeys([*names, *config.email_triage_agent_extra_categories])
            ),
            config=config,
        )
        agent_path = AgentPath(
            agent=agent,
            guardrails=[PromptInjectionGuardrail()],
            executor=wiring.executor(dry_run=mode.agent_dry_run),
            usage=AgentUsage(max_calls=config.email_triage_max_agent_calls_per_run),
            concurrency=config.email_triage_concurrency,
        )
    return EmailTriagePipeline(
        processing=processing,
        rules_executor=wiring.executor(dry_run=mode.rules_dry_run),
        agent_path=agent_path,
    )


def build_answer_executor(
    *,
    gmail: GmailClient,
    rules: Sequence[KeywordRule],
    mode: RunMode,
    config: Settings,
) -> TriageExecutor:
    """For the user's answers to pending decisions, in the mode of the agent."""
    return _Wiring(gmail, rules, config).executor(dry_run=mode.agent_dry_run)
