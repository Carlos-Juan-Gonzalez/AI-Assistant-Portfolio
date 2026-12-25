import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from app.integrations.gmail.auth import GmailTokenManager, OAuthToken
from app.integrations.gmail.client import GMAIL_API_URL, GmailClient
from app.integrations.gmail.exceptions import (
    GmailAuthError,
    GmailMessageNotFound,
    GmailNotAuthorized,
    GmailUnavailable,
)

TOKEN_URI = "https://oauth2.example.test/token"
Handler = Callable[[httpx.Request], httpx.Response]


@pytest.fixture
def credentials_file(tmp_path: Path) -> Path:
    path = tmp_path / "credentials.json"
    path.write_text(
        json.dumps(
            {"installed": {"client_id": "cid", "client_secret": "secret", "token_uri": TOKEN_URI}}
        )
    )
    return path


@pytest.fixture
def token_file(tmp_path: Path) -> Path:
    return tmp_path / "token.json"


def write_token(path: Path, *, access_token: str | None, expires_in: timedelta) -> None:
    OAuthToken(
        refresh_token="refresh-1",
        access_token=access_token,
        expiry=datetime.now(UTC) + expires_in,
    ).save(path)


class FakeGoogle:
    """Simulates the OAuth endpoint and the Gmail API, and records the requests."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.refresh_count = 0
        self.valid_tokens = {"valid-token"}
        self.api: Handler = lambda request: httpx.Response(200, json={"ok": True})
        self.refresh_response: httpx.Response | None = None

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if str(request.url) == TOKEN_URI:
            self.refresh_count += 1
            if self.refresh_response is not None:
                return self.refresh_response
            new_token = f"refreshed-{self.refresh_count}"
            self.valid_tokens = {new_token}
            return httpx.Response(200, json={"access_token": new_token, "expires_in": 3600})

        bearer = request.headers["Authorization"].removeprefix("Bearer ")
        if bearer not in self.valid_tokens:
            return httpx.Response(401, json={"error": {"message": "Invalid Credentials"}})
        return self.api(request)


def make_client(
    google: FakeGoogle, credentials_file: Path, token_file: Path
) -> GmailClient:
    http = httpx.AsyncClient(transport=httpx.MockTransport(google))
    tokens = GmailTokenManager(credentials_file=credentials_file, token_file=token_file, http=http)
    return GmailClient(http=http, tokens=tokens, backoff_seconds=0)


async def test_valid_token_is_used_without_refresh(credentials_file, token_file) -> None:
    write_token(token_file, access_token="valid-token", expires_in=timedelta(hours=1))
    google = FakeGoogle()
    client = make_client(google, credentials_file, token_file)

    await client.get_profile()

    assert google.refresh_count == 0
    assert google.requests[0].url == httpx.URL(f"{GMAIL_API_URL}/profile")


async def test_expired_token_is_refreshed_and_persisted(credentials_file, token_file) -> None:
    write_token(token_file, access_token="old-token", expires_in=timedelta(minutes=-5))
    google = FakeGoogle()
    client = make_client(google, credentials_file, token_file)

    await client.get_profile()

    assert google.refresh_count == 1
    refresh_body = dict(httpx.QueryParams(google.requests[0].content.decode()))
    assert refresh_body == {
        "client_id": "cid",
        "client_secret": "secret",
        "refresh_token": "refresh-1",
        "grant_type": "refresh_token",
    }
    stored = OAuthToken.load(token_file)
    assert stored.access_token == "refreshed-1"
    assert stored.refresh_token == "refresh-1"
    assert not stored.is_expired()


async def test_token_about_to_expire_is_refreshed(credentials_file, token_file) -> None:
    write_token(token_file, access_token="valid-token", expires_in=timedelta(seconds=30))
    google = FakeGoogle()
    client = make_client(google, credentials_file, token_file)

    await client.get_profile()

    assert google.refresh_count == 1


async def test_401_forces_refresh_and_retries_once(credentials_file, token_file) -> None:
    # The token looks valid but Google rejects it (e.g. revoked).
    write_token(token_file, access_token="revoked-token", expires_in=timedelta(hours=1))
    google = FakeGoogle()
    client = make_client(google, credentials_file, token_file)

    assert await client.get_profile() == {"ok": True}
    assert google.refresh_count == 1


async def test_missing_token_file_raises_not_authorized(credentials_file, token_file) -> None:
    client = make_client(FakeGoogle(), credentials_file, token_file)

    with pytest.raises(GmailNotAuthorized, match="authorize"):
        await client.get_profile()


@pytest.mark.parametrize("description", [{}, {"error_description": "Token has been revoked."}])
async def test_revoked_refresh_token_raises_not_authorized(
    credentials_file, token_file, description
) -> None:
    write_token(token_file, access_token=None, expires_in=timedelta(0))
    google = FakeGoogle()
    google.refresh_response = httpx.Response(400, json={"error": "invalid_grant"} | description)
    client = make_client(google, credentials_file, token_file)

    with pytest.raises(GmailNotAuthorized):
        await client.get_profile()


async def test_other_refresh_errors_raise_auth_error(credentials_file, token_file) -> None:
    write_token(token_file, access_token=None, expires_in=timedelta(0))
    google = FakeGoogle()
    google.refresh_response = httpx.Response(401, json={"error": "invalid_client"})
    client = make_client(google, credentials_file, token_file)

    with pytest.raises(GmailAuthError):
        await client.get_profile()


async def test_retries_on_429_then_succeeds(credentials_file, token_file) -> None:
    write_token(token_file, access_token="valid-token", expires_in=timedelta(hours=1))
    google = FakeGoogle()
    responses = iter([httpx.Response(429), httpx.Response(503), httpx.Response(200, json={})])
    google.api = lambda request: next(responses)
    client = make_client(google, credentials_file, token_file)

    assert await client.get_profile() == {}
    assert len(google.requests) == 3


async def test_gives_up_after_max_retries(credentials_file, token_file) -> None:
    write_token(token_file, access_token="valid-token", expires_in=timedelta(hours=1))
    google = FakeGoogle()
    google.api = lambda request: httpx.Response(503)
    client = make_client(google, credentials_file, token_file)

    with pytest.raises(GmailUnavailable):
        await client.get_profile()
    assert len(google.requests) == 4  # 1 attempt + 3 retries


async def test_get_message_404_raises_not_found(credentials_file, token_file) -> None:
    write_token(token_file, access_token="valid-token", expires_in=timedelta(hours=1))
    google = FakeGoogle()
    google.api = lambda request: httpx.Response(404, json={"error": {"message": "Not Found"}})
    client = make_client(google, credentials_file, token_file)

    with pytest.raises(GmailMessageNotFound):
        await client.get_message("nope")


async def test_iter_messages_follows_pages_and_respects_limit(
    credentials_file, token_file
) -> None:
    write_token(token_file, access_token="valid-token", expires_in=timedelta(hours=1))
    pages = {
        None: {"messages": [{"id": "1", "threadId": "t"}, {"id": "2", "threadId": "t"}],
               "nextPageToken": "p2"},
        "p2": {"messages": [{"id": "3", "threadId": "t"}]},
    }
    google = FakeGoogle()
    google.api = lambda request: httpx.Response(
        200, json=pages[request.url.params.get("pageToken")]
    )
    client = make_client(google, credentials_file, token_file)

    all_ids = [ref.id async for ref in client.iter_messages(query="is:unread")]
    limited = [ref.id async for ref in client.iter_messages(limit=1)]

    assert all_ids == ["1", "2", "3"]
    assert limited == ["1"]
    assert google.requests[0].url.params["q"] == "is:unread"


async def test_list_messages_sends_repeated_label_params(credentials_file, token_file) -> None:
    write_token(token_file, access_token="valid-token", expires_in=timedelta(hours=1))
    google = FakeGoogle()
    google.api = lambda request: httpx.Response(200, json={"resultSizeEstimate": 0})
    client = make_client(google, credentials_file, token_file)

    page = await client.list_messages(label_ids=["INBOX", "UNREAD"])

    assert page.messages == []
    assert google.requests[0].url.params.get_list("labelIds") == ["INBOX", "UNREAD"]


async def test_trash_posts_to_trash_endpoint(credentials_file, token_file) -> None:
    write_token(token_file, access_token="valid-token", expires_in=timedelta(hours=1))
    google = FakeGoogle()
    client = make_client(google, credentials_file, token_file)

    await client.trash("m1")

    assert google.requests[0].method == "POST"
    assert google.requests[0].url.path.endswith("/messages/m1/trash")


async def test_get_message_metadata_headers(credentials_file, token_file) -> None:
    write_token(token_file, access_token="valid-token", expires_in=timedelta(hours=1))
    google = FakeGoogle()
    client = make_client(google, credentials_file, token_file)

    await client.get_message("m1", format="metadata", metadata_headers=["From", "Subject"])

    params = google.requests[0].url.params
    assert params["format"] == "metadata"
    assert params.get_list("metadataHeaders") == ["From", "Subject"]


async def test_modify_labels_sends_body(credentials_file, token_file) -> None:
    write_token(token_file, access_token="valid-token", expires_in=timedelta(hours=1))
    google = FakeGoogle()
    client = make_client(google, credentials_file, token_file)

    await client.archive("m1")

    request = google.requests[0]
    assert request.method == "POST"
    assert request.url.path.endswith("/messages/m1/modify")
    assert json.loads(request.content) == {"addLabelIds": [], "removeLabelIds": ["INBOX"]}
