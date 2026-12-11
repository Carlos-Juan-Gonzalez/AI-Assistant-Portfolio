from httpx import AsyncClient

from app.test.integration.conftest import FakeGmailClient

GMAIL = "/api/v1/emails/gmail/messages"


async def test_list_latest_gmail_messages(client: AsyncClient, gmail: FakeGmailClient) -> None:
    gmail.add_message("m1", subject="First")
    gmail.add_message("m2", subject="Second")
    gmail.add_message("m3", subject="Archived", labels=["CATEGORY_UPDATES"])

    response = await client.get(GMAIL, params={"limit": 5})

    assert response.status_code == 200
    body = response.json()
    assert [m["gmail_id"] for m in body] == ["m1", "m2"]  # only INBOX by default
    assert body[0]["subject"] == "First"
    assert body[0]["sender"] == "Sender <sender@example.com>"
    assert "parts" not in body[0]
    assert all(call[1].get("format") == "metadata" for call in gmail.calls[1:])


async def test_list_gmail_messages_passes_query_label_and_limit(
    client: AsyncClient, gmail: FakeGmailClient
) -> None:
    response = await client.get(
        GMAIL, params={"limit": 3, "query": "is:unread", "label": ["INBOX", "UNREAD"]}
    )

    assert response.status_code == 200
    assert gmail.calls[0] == (
        "iter_messages",
        {"query": "is:unread", "labels": {"INBOX", "UNREAD"}, "limit": 3},
    )


async def test_read_gmail_message(client: AsyncClient, gmail: FakeGmailClient) -> None:
    gmail.add_message("m1", subject="Hello")

    response = await client.get(f"{GMAIL}/m1")

    assert response.status_code == 200
    body = response.json()
    assert body["gmail_id"] == "m1"
    assert body["subject"] == "Hello"
    assert body["parts"] == [{"mime_type": "text/plain", "data": "hello"}]  # decoded


async def test_read_missing_gmail_message_returns_404(client: AsyncClient) -> None:
    response = await client.get(f"{GMAIL}/nope")

    assert response.status_code == 404
    assert response.json()["error"] == "GmailMessageNotFound"


async def test_trash_gmail_message(client: AsyncClient, gmail: FakeGmailClient) -> None:
    gmail.add_message("m1")

    response = await client.delete(f"{GMAIL}/m1")

    assert response.status_code == 204
    assert ("trash", "m1") in gmail.calls
    assert "TRASH" in gmail.messages["m1"]["labelIds"]


async def test_trash_updates_local_copy_labels(
    client: AsyncClient, gmail: FakeGmailClient
) -> None:
    gmail.add_message("m1")
    stored = await client.post(
        "/api/v1/emails",
        json={"gmail_id": "m1", "thread_id": "thread-m1", "label_ids": ["INBOX"]},
    )

    await client.delete(f"{GMAIL}/m1")

    local = await client.get(f"/api/v1/emails/{stored.json()['id']}")
    assert local.json()["label_ids"] == ["TRASH"]


async def test_trash_missing_gmail_message_returns_404(client: AsyncClient) -> None:
    response = await client.delete(f"{GMAIL}/nope")
    assert response.status_code == 404


async def test_local_routes_still_work_with_numeric_ids(client: AsyncClient) -> None:
    # /gmail/... is declared before /{email_id}; a numeric id still hits the local DB.
    response = await client.get("/api/v1/emails/999")
    assert response.json()["error"] == "EmailNotFound"
