from app.core.exceptions import (
    ConflictError,
    DomainError,
    ExternalServiceError,
    NotFoundError,
)


class AgentClassificationError(ExternalServiceError):
    """The classification agent ended without a valid structured result."""

    def __init__(self, gmail_id: str, reason: str) -> None:
        super().__init__(f"Agent could not classify email {gmail_id!r}: {reason}")
        self.gmail_id = gmail_id
        self.reason = reason


class EmailDecodeError(DomainError):
    """A part's `data` is not valid base64/base64url."""

    def __init__(self, reason: str) -> None:
        super().__init__(f"Could not decode email part data: {reason}")


class KeywordProposalNotFound(NotFoundError):
    def __init__(self, proposal_id: str) -> None:
        super().__init__(f"Keyword proposal {proposal_id!r} not found")
        self.proposal_id = proposal_id


class KeywordProposalAlreadyResolved(ConflictError):
    def __init__(self, proposal_id: str, status: str) -> None:
        super().__init__(f"Keyword proposal {proposal_id!r} is already {status}")
        self.proposal_id = proposal_id


# --- Keyword rule groups ---------------------------------------------------------------


class KeywordGroupNotFound(NotFoundError):
    def __init__(self, group_id: int | str) -> None:
        super().__init__(f"Keyword rule group {group_id!r} not found")
        self.group_id = group_id


class SignalNotFound(NotFoundError):
    def __init__(self, group_id: int, signal_id: int) -> None:
        super().__init__(f"Signal {signal_id} not found in group {group_id}")
        self.group_id = group_id
        self.signal_id = signal_id


class KeywordGroupLabelConflict(ConflictError):
    """Another group already has this label (compared ignoring case, as Gmail does)."""

    def __init__(self, label: str) -> None:
        super().__init__(f"A keyword rule group with label {label!r} already exists")
        self.label = label


class DuplicateSignal(ConflictError):
    """The group already has this signal (same type and normalized value)."""

    def __init__(self, group_id: int | None) -> None:
        super().__init__(
            f"Keyword rule group {group_id} already has one of these signals "
            "(texts are compared ignoring case, accents and extra spaces; "
            "senders ignoring case)"
        )
        self.group_id = group_id


class InvalidKeywordGroup(DomainError):
    """The group would break a rule (reserved label, active without signals...)."""


# --- Triage runs -----------------------------------------------------------------------


class LabelUnavailable(DomainError):
    """A label could not be found or created: the email must not be archived."""

    def __init__(self, label: str) -> None:
        super().__init__(f"Gmail label {label!r} could not be found or created")
        self.label = label


class TriageAlreadyRunning(ConflictError):
    """Another process holds the lock of real runs."""

    def __init__(self) -> None:
        super().__init__("Another real triage run is in progress")


class TriageInterrupted(DomainError):
    """The run was asked to stop before processing every email."""

    def __init__(self, processed: int, pending: int) -> None:
        super().__init__(
            f"Triage stopped after {processed} emails; {pending} were not processed"
        )
        self.processed = processed
        self.pending = pending


# --- Triage results --------------------------------------------------------------------


class TriageResultNotFound(NotFoundError):
    def __init__(self, result_id: int) -> None:
        super().__init__(f"Triage result {result_id} not found")
        self.result_id = result_id


# --- Pending decisions ------------------------------------------------------------------


class DecisionNotFound(NotFoundError):
    def __init__(self, decision_id: int) -> None:
        super().__init__(f"Pending decision {decision_id} not found")
        self.decision_id = decision_id


class DecisionAlreadyClosed(ConflictError):
    """Resolved, or superseded by a later result of the same email."""

    def __init__(self, decision_id: int, status: str) -> None:
        super().__init__(f"Decision {decision_id} is already {status}")
        self.decision_id = decision_id


class DecisionEmailMoved(ConflictError):
    """The email is not where triage left it: the user's changes are respected."""

    def __init__(self, decision_id: int, expected: str) -> None:
        super().__init__(
            f"The email of decision {decision_id} was moved in Gmail: "
            f"it no longer has the label {expected!r}"
        )
        self.decision_id = decision_id


class UnknownCategory(DomainError):
    def __init__(self, category: str) -> None:
        super().__init__(
            f"Unknown category {category!r}: use the label of a rule group, one of "
            "the agent's extra categories or an existing Gmail label"
        )
        self.category = category


class DecisionNotApplied(ExternalServiceError):
    """Gmail rejected the change: the decision is still pending."""

    def __init__(self, decision_id: int, reason: str) -> None:
        super().__init__(f"Decision {decision_id} could not be applied: {reason}")
        self.decision_id = decision_id
