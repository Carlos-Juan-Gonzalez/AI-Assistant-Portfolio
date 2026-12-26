"""Is Claude down, or did only this request fail? Decided here and nowhere else.

- Claude is not available (credentials, usage limit, overload, 5xx, timeout,
  network, the process...): ClaudeAgentUnavailable, with its cause. The next
  request would fail too, so callers stop asking.
- Anything else (invalid output, turns exhausted...) belongs to the request:
  these functions return None and the caller raises its own error.
"""

from claude_agent_sdk import (
    AssistantMessage,
    CLIConnectionError,
    ProcessError,
    ResultError,
    ResultMessage,
)

from app.integrations.claude_agent.exceptions import (
    ClaudeAgentUnavailable,
    UnavailableCause,
)

_BY_STATUS = {
    401: UnavailableCause.AUTH,
    402: UnavailableCause.BILLING,
    403: UnavailableCause.AUTH,
    404: UnavailableCause.MODEL,
    408: UnavailableCause.TIMEOUT,
    429: UnavailableCause.RATE_LIMIT,
    504: UnavailableCause.TIMEOUT,
    529: UnavailableCause.OVERLOADED,
}
# AssistantMessage.error, set by Claude Code on the message of a failed call.
_BY_MESSAGE_ERROR = {
    "authentication_failed": UnavailableCause.AUTH,
    "billing_error": UnavailableCause.BILLING,
    "rate_limit": UnavailableCause.RATE_LIMIT,
    "server_error": UnavailableCause.SERVER_ERROR,
}
_REQUEST_ERROR = "invalid_request"


def _cause(
    *,
    status: int | None,
    subtype: str | None,
    terminal_reason: str | None,
    message_error: str | None,
) -> UnavailableCause | None:
    if status is not None:
        if status in _BY_STATUS:
            return _BY_STATUS[status]
        if status >= 500:
            return UnavailableCause.SERVER_ERROR
    if message_error in _BY_MESSAGE_ERROR:
        return _BY_MESSAGE_ERROR[message_error]
    if status is not None or message_error == _REQUEST_ERROR:
        return None  # another 4xx: the request itself
    # The loop ended by an API error without any HTTP answer.
    if terminal_reason == "api_error" or subtype == "success":
        return UnavailableCause.NETWORK
    return None


def unavailable_from_result(
    result: ResultMessage, last_message: AssistantMessage | None = None
) -> ClaudeAgentUnavailable | None:
    """For a finished session; None if it worked or only the request failed."""
    if not result.is_error:
        return None
    cause = _cause(
        status=result.api_error_status,
        subtype=result.subtype,
        terminal_reason=result.terminal_reason,
        message_error=last_message.error if last_message else None,
    )
    return ClaudeAgentUnavailable(cause) if cause else None


def unavailable_from_exception(
    exc: Exception, last_message: AssistantMessage | None = None
) -> ClaudeAgentUnavailable | None:
    """For an exception raised while the session was open."""
    if isinstance(exc, ClaudeAgentUnavailable):
        return exc
    if isinstance(exc, TimeoutError):
        return ClaudeAgentUnavailable(UnavailableCause.TIMEOUT)
    if isinstance(exc, ResultError):  # a ProcessError that says why
        cause = _cause(
            status=exc.api_error_status,
            subtype=exc.subtype,
            terminal_reason=exc.terminal_reason,
            message_error=last_message.error if last_message else None,
        )
        return ClaudeAgentUnavailable(cause) if cause else None
    if isinstance(exc, ProcessError | CLIConnectionError):
        return ClaudeAgentUnavailable(UnavailableCause.PROCESS)
    if isinstance(exc, OSError):
        return ClaudeAgentUnavailable(UnavailableCause.NETWORK)
    return None
