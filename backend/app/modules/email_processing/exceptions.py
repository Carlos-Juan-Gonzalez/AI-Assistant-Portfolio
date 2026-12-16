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
