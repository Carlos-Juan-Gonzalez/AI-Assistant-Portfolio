class DomainError(Exception):
    """Base class for business errors. HTTP-agnostic; the mapping lives in app/api/errors.py."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class NotFoundError(DomainError):
    pass


class ConflictError(DomainError):
    pass


class ExternalServiceError(DomainError):
    """Failure of an external service (Gmail, ...)."""
