from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse

from app.core.exceptions import (
    ConflictError,
    DomainError,
    ExternalServiceError,
    NotFoundError,
)
from app.core.logging import get_logger

log = get_logger(__name__)

_STATUS_BY_ERROR: list[tuple[type[DomainError], int]] = [
    (NotFoundError, status.HTTP_404_NOT_FOUND),
    (ConflictError, status.HTTP_409_CONFLICT),
    (ExternalServiceError, status.HTTP_502_BAD_GATEWAY),
]


async def _domain_error_handler(request: Request, exc: Exception) -> JSONResponse:
    status_code = next(
        (code for error_cls, code in _STATUS_BY_ERROR if isinstance(exc, error_cls)),
        status.HTTP_400_BAD_REQUEST,
    )
    message = exc.message if isinstance(exc, DomainError) else str(exc)
    if isinstance(exc, ExternalServiceError):
        # 4xx are the client's business; a failing dependency is ours to see.
        log.warning(
            "api.external_service_error",
            error_type=type(exc).__name__,
            error=message,
            method=request.method,
            path=request.url.path,
        )
    return JSONResponse(
        status_code=status_code,
        content={"error": type(exc).__name__, "detail": message},
    )


def register_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(DomainError, _domain_error_handler)
