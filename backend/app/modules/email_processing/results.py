"""From the outcome of an email to the rows that are stored."""

from app.modules.email_processing.models import PendingDecision, TriageResult
from app.modules.email_processing.schemas import DecisionStatus, TriageOutcome
from app.modules.emails.schemas import EmailCreate


def result_row(
    batch_id: str,
    gmail_id: str,
    thread_id: str | None,
    email: EmailCreate | None,
    outcome: TriageOutcome,
) -> TriageResult:
    decision = outcome.decision
    match = outcome.classification
    return TriageResult(
        batch_id=batch_id,
        run_id=outcome.run_id,
        gmail_id=gmail_id,
        thread_id=email.thread_id if email else thread_id,
        sender=email.sender if email else None,
        subject=email.subject if email else None,
        email_date=email.date if email else None,
        source=outcome.source.value,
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
        guardrail_signals=[
            signal.model_dump(mode="json") for signal in outcome.guardrail_signals
        ],
        error=outcome.error,
    )


def decision_row(result: TriageResult, outcome: TriageOutcome) -> PendingDecision | None:
    """The question for the user, if there is one (result_id is set on saving)."""
    pending = outcome.pending
    if pending is None:
        return None
    return PendingDecision(
        run_id=result.run_id,
        gmail_id=result.gmail_id,
        thread_id=result.thread_id,
        sender=result.sender,
        subject=result.subject,
        email_date=result.email_date,
        dry_run=result.dry_run,
        status=DecisionStatus.PENDING.value,
        reason=pending.reason.value,
        question=pending.question,
        suggestions=[s.model_dump(mode="json") for s in pending.suggestions],
        confidence=result.confidence,
        reasoning=result.reasoning,
        category=result.category,
        action=result.action,
    )
