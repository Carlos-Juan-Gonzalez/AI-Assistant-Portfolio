from app.core.exceptions import ExternalServiceError, NotFoundError


class GmailError(ExternalServiceError):
    """Base class for Gmail integration errors."""


class GmailNotAuthorized(GmailError):
    """No valid token: token.json is missing or the refresh token was revoked/expired."""


class GmailAuthError(GmailError):
    """Token refresh failed (misconfigured credentials, unexpected response)."""


class GmailUnavailable(GmailError):
    """Gmail is unreachable (network, timeouts or 5xx/429 after exhausting retries)."""


class GmailApiError(GmailError):
    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(f"Gmail API {status_code}: {message}")
        self.status_code = status_code


def is_authorization_error(exc: BaseException) -> bool:
    """No call will work until the access to Gmail is fixed."""
    return isinstance(exc, GmailNotAuthorized | GmailAuthError) or (
        isinstance(exc, GmailApiError) and exc.status_code == 401
    )


class GmailMessageNotFound(NotFoundError):
    def __init__(self, message_id: str) -> None:
        super().__init__(f"Gmail message {message_id!r} not found")
        self.message_id = message_id
