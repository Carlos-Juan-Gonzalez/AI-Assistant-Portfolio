"""Async client for the Gmail REST API (users.me)."""

import asyncio
import logging
from collections.abc import AsyncIterator, Iterable
from typing import Any, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field

from app.integrations.gmail.auth import GmailTokenManager
from app.integrations.gmail.exceptions import (
    GmailApiError,
    GmailMessageNotFound,
    GmailUnavailable,
)

logger = logging.getLogger(__name__)

GMAIL_API_URL = "https://gmail.googleapis.com/gmail/v1/users/me"
RETRYABLE_STATUS = {429, 500, 502, 503, 504}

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
    ) -> dict[str, Any]:
        url = f"{self._base_url}{path}"
        token = await self._tokens.get_access_token()
        refreshed_after_401 = False
        attempt = 0

        while True:
            try:
                response = await self._http.request(
                    method,
                    url,
                    params=params,
                    json=json,
                    headers={"Authorization": f"Bearer {token}"},
                )
            except httpx.TransportError as exc:
                if attempt >= self._max_retries:
                    raise GmailUnavailable(f"Gmail is not responding: {exc}") from exc
                await self._sleep_before_retry(attempt, None)
                attempt += 1
                continue

            if response.status_code == 401 and not refreshed_after_401:
                # Token revoked or expired earlier than expected: refresh once.
                token = await self._tokens.get_access_token(stale_token=token)
                refreshed_after_401 = True
                continue

            if response.status_code in RETRYABLE_STATUS and attempt < self._max_retries:
                await self._sleep_before_retry(attempt, response)
                attempt += 1
                continue

            if response.status_code == 404 and resource_id is not None:
                raise GmailMessageNotFound(resource_id)
            if response.status_code in RETRYABLE_STATUS:
                raise GmailUnavailable(
                    f"Gmail still returned {response.status_code} after "
                    f"{self._max_retries} retries"
                )
            if response.is_error:
                raise GmailApiError(response.status_code, _error_message(response))

            return response.json() if response.content else {}

    async def _sleep_before_retry(self, attempt: int, response: httpx.Response | None) -> None:
        delay = self._backoff_seconds * 2**attempt
        if response is not None and (retry_after := response.headers.get("Retry-After")):
            try:
                delay = max(delay, float(retry_after))
            except ValueError:
                pass
        logger.warning("Retrying Gmail request in %.1fs (attempt %d)", delay, attempt + 1)
        await asyncio.sleep(delay)


def _error_message(response: httpx.Response) -> str:
    try:
        return str(response.json()["error"]["message"])
    except (ValueError, KeyError, TypeError):
        return response.text[:200]
