"""Async client for the Gmail REST API (users.me)."""

from collections.abc import AsyncIterator, Callable, Iterable
from typing import Any, Literal, Protocol

import httpx
from pydantic import BaseModel, ConfigDict, Field
from tenacity import (
    AsyncRetrying,
    RetryCallState,
    retry_if_exception,
    stop_after_attempt,
)

from app.core.config import Settings
from app.core.logging import get_logger
from app.integrations.gmail.auth import GmailTokenManager
from app.integrations.gmail.exceptions import (
    GmailApiError,
    GmailMessageNotFound,
    GmailUnavailable,
)

log = get_logger(__name__)

GMAIL_API_URL = "https://gmail.googleapis.com/gmail/v1/users/me"
RETRYABLE_STATUS = {429, 500, 502, 503, 504}
# Failures after which a request was certainly NOT processed by Gmail: the only
# ones retried for non-idempotent calls (a retried 5xx could apply them twice).
SAFE_RETRY_STATUS = {429}

MessageFormat = Literal["full", "metadata", "minimal", "raw"]


class GmailMessageRef(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    id: str
    thread_id: str = Field(alias="threadId")


class GmailMessagePage(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    messages: list[GmailMessageRef] = []
    next_page_token: str | None = Field(default=None, alias="nextPageToken")
    result_size_estimate: int = Field(default=0, alias="resultSizeEstimate")


class GmailReader(Protocol):
    """The read-only part of GmailClient: listing messages and labels, reading one."""

    def iter_messages(
        self,
        *,
        query: str | None = None,
        label_ids: Iterable[str] = (),
        limit: int | None = None,
        page_size: int = 100,
    ) -> AsyncIterator[GmailMessageRef]: ...

    async def get_message(
        self,
        message_id: str,
        *,
        format: MessageFormat = "full",
        metadata_headers: Iterable[str] = (),
    ) -> dict[str, Any]: ...

    async def list_labels(self) -> list[dict[str, Any]]: ...


class GmailClient:
    def __init__(
        self,
        *,
        http: httpx.AsyncClient,
        tokens: GmailTokenManager,
        base_url: str = GMAIL_API_URL,
        max_retries: int = 3,
        backoff_seconds: float = 0.5,
    ) -> None:
        self._http = http
        self._tokens = tokens
        self._base_url = base_url
        self._max_retries = max_retries
        self._backoff_seconds = backoff_seconds

    # --- Messages -------------------------------------------------------------

    async def list_messages(
        self,
        *,
        query: str | None = None,
        label_ids: Iterable[str] = (),
        max_results: int = 100,
        page_token: str | None = None,
        include_spam_trash: bool = False,
    ) -> GmailMessagePage:
        """One page of message ids. `query` uses Gmail search syntax."""
        params: dict[str, Any] = {
            "maxResults": max_results,
            "includeSpamTrash": str(include_spam_trash).lower(),
        }
        if query:
            params["q"] = query
        if labels := list(label_ids):
            params["labelIds"] = labels
        if page_token:
            params["pageToken"] = page_token

        data = await self._request("GET", "/messages", params=params)
        return GmailMessagePage.model_validate(data)

    async def iter_messages(
        self,
        *,
        query: str | None = None,
        label_ids: Iterable[str] = (),
        limit: int | None = None,
        page_size: int = 100,
    ) -> AsyncIterator[GmailMessageRef]:
        """Iterate over all pages (up to `limit` messages if given)."""
        labels = list(label_ids)
        page_token: str | None = None
        yielded = 0
        while True:
            page = await self.list_messages(
                query=query, label_ids=labels, max_results=page_size, page_token=page_token
            )
            for ref in page.messages:
                if limit is not None and yielded >= limit:
                    return
                yield ref
                yielded += 1
            if not page.next_page_token:
                return
            page_token = page.next_page_token

    async def get_message(
        self,
        message_id: str,
        *,
        format: MessageFormat = "full",
        metadata_headers: Iterable[str] = (),
    ) -> dict[str, Any]:
        """Message exactly as Gmail returns it; suitable for EmailCreate.from_gmail.

        `metadata_headers` only applies with format=metadata (limits the returned headers).
        """
        params: dict[str, Any] = {"format": format}
        if headers := list(metadata_headers):
            params["metadataHeaders"] = headers
        return await self._request(
            "GET", f"/messages/{message_id}", params=params, resource_id=message_id
        )

    async def trash(self, message_id: str) -> dict[str, Any]:
        """Move the message to trash (recoverable for 30 days). Returns the updated message."""
        return await self._request(
            "POST", f"/messages/{message_id}/trash", resource_id=message_id
        )

    async def modify_labels(
        self,
        message_id: str,
        *,
        add: Iterable[str] = (),
        remove: Iterable[str] = (),
    ) -> dict[str, Any]:
        body = {"addLabelIds": list(add), "removeLabelIds": list(remove)}
        return await self._request(
            "POST", f"/messages/{message_id}/modify", json=body, resource_id=message_id
        )

    async def archive(self, message_id: str) -> dict[str, Any]:
        return await self.modify_labels(message_id, remove=["INBOX"])

    # --- Labels and profile -----------------------------------------------------

    async def list_labels(self) -> list[dict[str, Any]]:
        data = await self._request("GET", "/labels")
        return data.get("labels", [])

    async def create_label(self, name: str) -> dict[str, Any]:
        """Create a user label ("Parent/Child" nests it). Returns the label with its id."""
        body = {
            "name": name,
            "labelListVisibility": "labelShow",
            "messageListVisibility": "show",
        }
        # Not idempotent: a duplicate name is rejected with 409 (see GmailLabels).
        return await self._request("POST", "/labels", json=body, idempotent=False)

    async def get_profile(self) -> dict[str, Any]:
        return await self._request("GET", "/profile")

    # --- Transport ------------------------------------------------------------

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
        resource_id: str | None = None,
        idempotent: bool = True,
    ) -> dict[str, Any]:
        """One API call with retries (tenacity) for transient failures.

        Retried: network errors and 429/5xx, with exponential backoff that
        honours Retry-After. Non-idempotent calls only retry connection
        failures and 429. A 401 refreshes the token once (not a retry).
        """
        url = f"{self._base_url}{path}"
        token = await self._tokens.get_access_token()
        refreshed_after_401 = False

        async def send() -> httpx.Response:
            nonlocal token, refreshed_after_401
            response = await self._http.request(
                method,
                url,
                params=params,
                json=json,
                headers={"Authorization": f"Bearer {token}"},
            )
            if response.status_code == 401 and not refreshed_after_401:
                # Token revoked or expired earlier than expected: refresh once.
                token = await self._tokens.get_access_token(stale_token=token)
                refreshed_after_401 = True
                return await send()
            if response.status_code in RETRYABLE_STATUS:
                raise _RetryableStatus(response)
            return response

        retrying = AsyncRetrying(
            stop=stop_after_attempt(self._max_retries + 1),
            wait=self._wait,
            retry=retry_if_exception(
                _is_retryable if idempotent else _is_safe_to_retry
            ),
            before_sleep=_log_retry(method, path),
            reraise=True,
        )
        try:
            response: httpx.Response = await retrying(send)
        except httpx.TransportError as exc:
            raise GmailUnavailable(f"Gmail is not responding: {exc}") from exc
        except _RetryableStatus as exc:
            attempts = retrying.statistics.get("attempt_number", 1)
            raise GmailUnavailable(
                f"Gmail still returned {exc.response.status_code} "
                f"after {attempts} attempt(s)"
            ) from None

        if response.status_code == 404 and resource_id is not None:
            raise GmailMessageNotFound(resource_id)
        if response.is_error:
            raise GmailApiError(response.status_code, _error_message(response))
        return response.json() if response.content else {}

    def _wait(self, retry_state: RetryCallState) -> float:
        """Exponential backoff (backoff_seconds * 2^n), or Retry-After if longer."""
        delay: float = self._backoff_seconds * 2 ** (retry_state.attempt_number - 1)
        exc = retry_state.outcome.exception() if retry_state.outcome else None
        if isinstance(exc, _RetryableStatus):
            retry_after = exc.response.headers.get("Retry-After")
            try:
                delay = max(delay, float(retry_after)) if retry_after else delay
            except ValueError:
                pass
        return delay


class _RetryableStatus(Exception):
    """Internal: a 429/5xx response, raised so tenacity can retry it."""

    def __init__(self, response: httpx.Response) -> None:
        super().__init__(f"HTTP {response.status_code}")
        self.response = response


def _is_retryable(exc: BaseException) -> bool:
    return isinstance(exc, httpx.TransportError | _RetryableStatus)


def _is_safe_to_retry(exc: BaseException) -> bool:
    if isinstance(exc, _RetryableStatus):
        return exc.response.status_code in SAFE_RETRY_STATUS
    return isinstance(exc, httpx.ConnectError | httpx.ConnectTimeout)


def _log_retry(method: str, path: str) -> Callable[[RetryCallState], None]:
    def before_sleep(retry_state: RetryCallState) -> None:
        exc = retry_state.outcome.exception() if retry_state.outcome else None
        log.warning(
            "gmail.request.retrying",
            method=method,
            path=path,
            attempt=retry_state.attempt_number,
            wait_s=round(retry_state.upcoming_sleep, 2),
            reason=str(exc),
        )

    return before_sleep


def _error_message(response: httpx.Response) -> str:
    try:
        return str(response.json()["error"]["message"])
    except (ValueError, KeyError, TypeError):
        return response.text[:200]


class ReadOnlyGmail:
    """Wraps a Gmail client exposing only its reads (GmailReader).

    Dry-run triage gets this instead of the client: there is no method that
    could modify the mailbox, not even by bypassing the type checker.
    """

    def __init__(self, gmail: GmailReader) -> None:
        self._gmail = gmail

    def iter_messages(
        self,
        *,
        query: str | None = None,
        label_ids: Iterable[str] = (),
        limit: int | None = None,
        page_size: int = 100,
    ) -> AsyncIterator[GmailMessageRef]:
        return self._gmail.iter_messages(
            query=query, label_ids=label_ids, limit=limit, page_size=page_size
        )

    async def get_message(
        self,
        message_id: str,
        *,
        format: MessageFormat = "full",
        metadata_headers: Iterable[str] = (),
    ) -> dict[str, Any]:
        return await self._gmail.get_message(
            message_id, format=format, metadata_headers=metadata_headers
        )

    async def list_labels(self) -> list[dict[str, Any]]:
        return await self._gmail.list_labels()


def create_gmail_client(http: httpx.AsyncClient, config: Settings) -> GmailClient:
    """The GmailClient used by the API lifespan and by non-HTTP entry points.

    The token is loaded on the first call, so this works even if
    secrets/token.json does not exist yet.
    """
    tokens = GmailTokenManager(
        credentials_file=config.gmail_credentials_file,
        token_file=config.gmail_token_file,
        http=http,
    )
    return GmailClient(http=http, tokens=tokens)
