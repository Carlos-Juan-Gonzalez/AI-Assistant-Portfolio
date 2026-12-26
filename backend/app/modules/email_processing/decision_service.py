"""Pending decisions: the questions the agent left, and the user's answers.

An answer is planned and applied like any other decision (same TriagePlanner
and appliers), in the mode of the agent path: with
EMAIL_TRIAGE_APPLY_AGENT_ACTIONS=false it is stored as resolved but Gmail is
not touched. Each answer adds a triage_results row with source `user`.
"""

from uuid import uuid4

from app.core.config import Settings
from app.core.logging import LogChannel, get_logger
from app.integrations.gmail.client import GmailClient, ReadOnlyGmail
from app.modules.email_processing.actions import INBOX, SPAM, GmailLabels
from app.modules.email_processing.exceptions import (
    DecisionAlreadyClosed,
    DecisionEmailMoved,
    DecisionNotApplied,
    DecisionNotFound,
)
from app.modules.email_processing.models import PendingDecision
from app.modules.email_processing.repository import (
    KeywordRuleRepository,
    PendingDecisionRepository,
)
from app.modules.email_processing.results import result_row
from app.modules.email_processing.run_mode import resolve_run_mode
from app.modules.email_processing.schemas import (
    DecisionPage,
    DecisionRead,
    DecisionResolution,
    DecisionSource,
    DecisionStatus,
    TriageDecision,
    TriageStatus,
)
from app.modules.email_processing.triage import build_answer_executor
from app.modules.emails.schemas import EmailCreate

log = get_logger(__name__)

_GONE = frozenset({SPAM, "TRASH"})


class DecisionService:
    def __init__(
        self,
        *,
        gmail: GmailClient,
        rules: KeywordRuleRepository,
        decisions: PendingDecisionRepository,
        config: Settings,
    ) -> None:
        self._gmail = gmail
        self._rules = rules
        self._decisions = decisions
        self._config = config

    async def get(self, decision_id: int) -> PendingDecision:
        decision = await self._decisions.get(decision_id)
        if decision is None:
            raise DecisionNotFound(decision_id)
        return decision

    async def search(
        self, status: DecisionStatus | None, *, offset: int = 0, limit: int = 50
    ) -> DecisionPage:
        items, total = await self._decisions.search(status, offset=offset, limit=limit)
        return DecisionPage(
            items=[DecisionRead.model_validate(item) for item in items],
            total=total,
            offset=offset,
            limit=limit,
        )

    async def resolve(
        self, decision_id: int, answer: DecisionResolution
    ) -> PendingDecision:
        """Apply the user's answer. If anything fails the decision stays pending."""
        mode = resolve_run_mode(False, self._config)
        # Locked until it is stored: two answers at once cannot both apply.
        async with self._decisions.claim(decision_id) as claim:
            pending = claim.decision
            if pending is None:
                raise DecisionNotFound(decision_id)
            if pending.status != DecisionStatus.PENDING:
                raise DecisionAlreadyClosed(decision_id, pending.status)

            email = EmailCreate.from_gmail(  # raises GmailMessageNotFound
                await self._gmail.get_message(pending.gmail_id, format="metadata")
            )
            await self._check_place(pending, set(email.label_ids))

            executor = build_answer_executor(
                gmail=self._gmail,
                rules=await self._rules.list_active_rules(),
                mode=mode,
                config=self._config,
            )
            outcome = await executor.execute_answer(
                pending.gmail_id,
                TriageDecision(
                    category=answer.category,
                    action=answer.action,
                    mark_as_read=answer.mark_as_read,
                    confidence=1.0,
                    reasoning=f"answer to pending decision {decision_id}",
                    source=DecisionSource.USER,
                ),
            )
            if outcome.status == TriageStatus.FAILED:
                raise DecisionNotApplied(decision_id, outcome.error or "unknown error")
            resolved = await claim.resolve(
                result_row(
                    uuid4().hex, pending.gmail_id, pending.thread_id, email, outcome
                )
            )
        log.info(
            "triage.decision.resolved",
            # In the agent's log: it completes the story of its run_id.
            channel=LogChannel.AGENT.value,
            run_id=resolved.run_id,
            decision_id=resolved.id,
            gmail_id=resolved.gmail_id,
            reason=resolved.reason,
            category=resolved.resolution_category,
            action=resolved.resolution_action,
            dry_run=resolved.resolution_dry_run,
            result_id=resolved.resolution_result_id,
        )
        return resolved

    async def _check_place(self, pending: PendingDecision, labels: set[str]) -> None:
        """Is the email where triage left it? In INBOX if the question comes from
        a dry run; with the review label otherwise."""
        if pending.dry_run:
            expected: str = INBOX
            label_id: str | None = INBOX
        else:
            expected = self._config.email_triage_review_label
            label_id = await GmailLabels(ReadOnlyGmail(self._gmail)).id_for(expected)
        if label_id not in labels or labels & _GONE:
            raise DecisionEmailMoved(pending.id, expected)
