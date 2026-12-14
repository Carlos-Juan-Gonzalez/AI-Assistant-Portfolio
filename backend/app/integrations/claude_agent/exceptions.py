from app.core.exceptions import DomainError, ExternalServiceError, NotFoundError


class ClaudeAgentError(ExternalServiceError):
    """Base class for Claude Agent SDK integration errors."""


class ClaudeAgentNotConfigured(ClaudeAgentError):
    """Neither CLAUDE_CODE_OAUTH_TOKEN nor ANTHROPIC_API_KEY is set."""


class ClaudeAgentUnavailable(ClaudeAgentError):
    """The Claude Code subprocess could not start or failed (CLI missing, crash, auth)."""


class InvalidUserId(DomainError):
    def __init__(self, user_id: str) -> None:
        super().__init__(f"Invalid user id {user_id!r}")
        self.user_id = user_id


class AgentSessionNotFound(NotFoundError):
    """The session does not exist or belongs to another user (indistinguishable on purpose)."""

    def __init__(self, session_id: str) -> None:
        super().__init__(f"Agent session {session_id!r} not found")
        self.session_id = session_id
