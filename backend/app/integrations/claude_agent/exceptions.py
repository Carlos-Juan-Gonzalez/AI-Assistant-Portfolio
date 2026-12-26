from enum import StrEnum

from app.core.exceptions import DomainError, ExternalServiceError, NotFoundError


class ClaudeAgentError(ExternalServiceError):
    """Base class for Claude Agent SDK integration errors."""


class UnavailableCause(StrEnum):
    """Why Claude cannot be used now, whatever the request was."""

    AUTH = "auth"  # missing, invalid or expired credentials
    BILLING = "billing"
    RATE_LIMIT = "rate_limit"
    OVERLOADED = "overloaded"
    SERVER_ERROR = "server_error"
    NETWORK = "network"
    TIMEOUT = "timeout"
    MODEL = "model"  # the configured model does not exist or is not allowed
    PROCESS = "process"  # Claude Code could not start or crashed


class ClaudeAgentUnavailable(ClaudeAgentError):
    """Claude itself is not available: not the fault of the request (see failures.py).

    The message never carries output of the SDK, which could hold content.
    """

    def __init__(self, cause: UnavailableCause, detail: str = "") -> None:
        super().__init__(
            f"Claude is not available ({cause})" + (f": {detail}" if detail else "")
        )
        self.cause = cause


class ClaudeAgentNotConfigured(ClaudeAgentUnavailable):
    """Neither CLAUDE_CODE_OAUTH_TOKEN nor ANTHROPIC_API_KEY is set."""

    def __init__(self) -> None:
        super().__init__(
            UnavailableCause.AUTH,
            "set CLAUDE_CODE_OAUTH_TOKEN (subscription) or ANTHROPIC_API_KEY (API)",
        )


class InvalidUserId(DomainError):
    def __init__(self, user_id: str) -> None:
        super().__init__(f"Invalid user id {user_id!r}")
        self.user_id = user_id


class AgentSessionNotFound(NotFoundError):
    """The session does not exist or belongs to another user (indistinguishable on purpose)."""

    def __init__(self, session_id: str) -> None:
        super().__init__(f"Agent session {session_id!r} not found")
        self.session_id = session_id
