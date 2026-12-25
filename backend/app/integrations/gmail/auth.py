"""Gmail OAuth token management: loading, automatic refresh and persistence."""

import asyncio
import json
import os
import tempfile
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

from app.core.logging import get_logger
from app.integrations.gmail.exceptions import (
    GmailAuthError,
    GmailNotAuthorized,
    GmailUnavailable,
)

log = get_logger(__name__)

# gmail.modify: read messages and change labels (archive, categories). No permanent delete.
GMAIL_SCOPES = ["https://www.googleapis.com/auth/gmail.modify"]

# Refresh slightly before expiry to avoid using a token that is about to expire.
EXPIRY_MARGIN = timedelta(seconds=60)

AUTHORIZE_HINT = "run `uv run python -m app.integrations.gmail.authorize` from backend/"


@dataclass(frozen=True)
class OAuthClientConfig:
    """OAuth client data (credentials.json downloaded from Google Cloud)."""

    client_id: str
    client_secret: str
    token_uri: str

    @classmethod
    def from_file(cls, path: Path) -> "OAuthClientConfig":
        if not path.is_file():
            raise GmailAuthError(f"OAuth credentials file not found: {path}")
        data = json.loads(path.read_text(encoding="utf-8"))
        section = data.get("installed") or data.get("web")
        if not section:
            raise GmailAuthError(f"{path} has no 'installed' or 'web' section")
        return cls(
            client_id=section["client_id"],
            client_secret=section["client_secret"],
            token_uri=section["token_uri"],
        )


@dataclass
class OAuthToken:
    refresh_token: str
    access_token: str | None = None
    expiry: datetime | None = None
    scopes: list[str] = field(default_factory=lambda: list(GMAIL_SCOPES))

    def is_expired(self, now: datetime | None = None) -> bool:
        if self.access_token is None or self.expiry is None:
            return True
        return (now or datetime.now(UTC)) >= self.expiry - EXPIRY_MARGIN

    @classmethod
    def load(cls, path: Path) -> "OAuthToken":
        if not path.is_file():
            raise GmailNotAuthorized(f"No Gmail token found at {path}; {AUTHORIZE_HINT}")
        data = json.loads(path.read_text(encoding="utf-8"))
        expiry = data.get("expiry")
        return cls(
            refresh_token=data["refresh_token"],
            access_token=data.get("access_token"),
            expiry=datetime.fromisoformat(expiry) if expiry else None,
            scopes=data.get("scopes", list(GMAIL_SCOPES)),
        )

    def save(self, path: Path) -> None:
        """Atomic write: a concurrent reader never sees a half-written file."""
        data: dict[str, Any] = {
            "refresh_token": self.refresh_token,
            "access_token": self.access_token,
            "expiry": self.expiry.isoformat() if self.expiry else None,
            "scopes": self.scopes,
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".token-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as tmp:
                json.dump(data, tmp, indent=2)
            os.replace(tmp_name, path)
        except BaseException:
            Path(tmp_name).unlink(missing_ok=True)
            raise


class GmailTokenManager:
    """Provides a valid access token, refreshing it when it expires.

    One instance per process (created in the lifespan). The lock prevents
    concurrent requests from refreshing the token at the same time.
    """

    def __init__(
        self,
        *,
        credentials_file: Path,
        token_file: Path,
        http: httpx.AsyncClient,
    ) -> None:
        self._credentials_file = credentials_file
        self._token_file = token_file
        self._http = http
        self._client_config: OAuthClientConfig | None = None
        self._token: OAuthToken | None = None
        self._lock = asyncio.Lock()

    async def get_access_token(self, *, stale_token: str | None = None) -> str:
        """Return a valid access token.

        `stale_token`: token the API just rejected with a 401. If it is still the
        current one, a refresh is forced; if another request already renewed it, reuse it.
        """
        async with self._lock:
            if self._token is None:
                self._token = OAuthToken.load(self._token_file)

            token = self._token
            if token.is_expired() or (stale_token and token.access_token == stale_token):
                token = await self._refresh(token)

            assert token.access_token is not None
            return token.access_token

    async def _refresh(self, token: OAuthToken) -> OAuthToken:
        if self._client_config is None:
            self._client_config = OAuthClientConfig.from_file(self._credentials_file)
        config = self._client_config

        try:
            response = await self._http.post(
                config.token_uri,
                data={
                    "client_id": config.client_id,
                    "client_secret": config.client_secret,
                    "refresh_token": token.refresh_token,
                    "grant_type": "refresh_token",
                },
            )
        except httpx.HTTPError as exc:
            raise GmailUnavailable(f"Could not reach {config.token_uri}: {exc}") from exc

        if response.status_code != 200:
            error = _oauth_error(response)
            if _oauth_code(response) == "invalid_grant":
                raise GmailNotAuthorized(
                    f"The refresh token has been revoked or has expired; {AUTHORIZE_HINT}"
                )
            raise GmailAuthError(f"Error refreshing the token ({response.status_code}): {error}")

        payload = response.json()
        refreshed = OAuthToken(
            # Google usually doesn't rotate the refresh token, but use the new one if provided.
            refresh_token=payload.get("refresh_token", token.refresh_token),
            access_token=payload["access_token"],
            expiry=datetime.now(UTC) + timedelta(seconds=int(payload["expires_in"])),
            scopes=payload["scope"].split() if "scope" in payload else token.scopes,
        )
        refreshed.save(self._token_file)
        self._token = refreshed
        log.info("gmail.token.refreshed", expires_at=refreshed.expiry)
        return refreshed


def _oauth_code(response: httpx.Response) -> str | None:
    """The machine-readable code; `_oauth_error` prefers the description."""
    try:
        body = response.json()
    except ValueError:
        return None
    return body.get("error") if isinstance(body, dict) else None


def _oauth_error(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return response.text[:200]
    return str(body.get("error_description") or body.get("error") or body)
