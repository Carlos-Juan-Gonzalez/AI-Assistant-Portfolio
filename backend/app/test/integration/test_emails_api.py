from typing import Any

from httpx import AsyncClient

EMAILS = "/api/v1/emails"


def email_payload(gmail_id: str = "msg-1", **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "gmail_id": gmail_id,
        "thread_id": "thread-1",
        "label_ids": ["INBOX", "UNREAD", "CATEGORY_UPDATES"],
        "snippet": "Hello",
        "sender": "Sender <sender@example.com>",
        "to": "recipient@example.com",
        "subject": "Subject",
        "date": "2026-12-11T08:08:37+00:00",
        "message_id": "<abc@example.com>",
        "parts": [
            {"mime_type": "text/plain", "data": "aGVsbG8"},
            {"mime_type": "text/html", "data": "PGI-aGVsbG88L2I-"},
        ],
    }
    payload.update(overrides)
    return payload


async def create_email(client: AsyncClient, **kwargs: Any) -> dict[str, Any]:
    response = await client.post(EMAILS, json=email_payload(**kwargs))
    assert response.status_code == 201, response.text
    return response.json()


async def test_health(client: AsyncClient) -> None:
    response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_health_db(client: AsyncClient) -> None:
    response = await client.get("/health/db")
    assert response.status_code == 200


async def test_create_email(client: AsyncClient) -> None:
    body = await create_email(client)

    assert body["id"] > 0
    assert body["gmail_id"] == "msg-1"
    assert body["label_ids"] == ["INBOX", "UNREAD", "CATEGORY_UPDATES"]
    assert [part["mime_type"] for part in body["parts"]] == ["text/plain", "text/html"]
    assert body["created_at"] and body["updated_at"]


async def test_create_duplicate_returns_409(client: AsyncClient) -> None:
    await create_email(client)

    response = await client.post(EMAILS, json=email_payload())

    assert response.status_code == 409
    assert response.json()["error"] == "EmailAlreadyExists"


async def test_create_invalid_payload_returns_422(client: AsyncClient) -> None:
    response = await client.post(EMAILS, json={"gmail_id": "missing-thread"})
    assert response.status_code == 422


async def test_get_email(client: AsyncClient) -> None:
    created = await create_email(client)

    response = await client.get(f"{EMAILS}/{created['id']}")

    assert response.status_code == 200
    assert response.json() == created


async def test_get_missing_email_returns_404(client: AsyncClient) -> None:
    response = await client.get(f"{EMAILS}/999")

    assert response.status_code == 404
    assert response.json()["error"] == "EmailNotFound"


async def test_list_emails_with_pagination(client: AsyncClient) -> None:
    for i in range(3):
        await create_email(client, gmail_id=f"msg-{i}")

    all_emails = (await client.get(EMAILS)).json()
    page = (await client.get(EMAILS, params={"offset": 1, "limit": 1})).json()

    assert [e["gmail_id"] for e in all_emails] == ["msg-0", "msg-1", "msg-2"]
    assert [e["gmail_id"] for e in page] == ["msg-1"]


async def test_list_emails_by_category(client: AsyncClient) -> None:
    await create_email(client, gmail_id="promo", label_ids=["INBOX", "CATEGORY_PROMOTIONS"])
    await create_email(client, gmail_id="social", label_ids=["INBOX", "CATEGORY_SOCIAL"])

    response = await client.get(EMAILS, params={"category": "CATEGORY_PROMOTIONS"})

    assert response.status_code == 200
    assert [e["gmail_id"] for e in response.json()] == ["promo"]


async def test_list_emails_rejects_unknown_category(client: AsyncClient) -> None:
    response = await client.get(EMAILS, params={"category": "NOPE"})
    assert response.status_code == 422


async def test_change_category_replaces_previous(client: AsyncClient) -> None:
    created = await create_email(client)

    response = await client.patch(
        f"{EMAILS}/{created['id']}/category", json={"category": "CATEGORY_PROMOTIONS"}
    )

    assert response.status_code == 200
    assert response.json()["label_ids"] == ["INBOX", "UNREAD", "CATEGORY_PROMOTIONS"]
    updates = await client.get(EMAILS, params={"category": "CATEGORY_UPDATES"})
    assert updates.json() == []


async def test_change_category_missing_email_returns_404(client: AsyncClient) -> None:
    response = await client.patch(
        f"{EMAILS}/999/category", json={"category": "CATEGORY_SOCIAL"}
    )
    assert response.status_code == 404


async def test_archive_removes_inbox_and_is_idempotent(client: AsyncClient) -> None:
    created = await create_email(client)

    first = await client.post(f"{EMAILS}/{created['id']}/archive")
    second = await client.post(f"{EMAILS}/{created['id']}/archive")

    assert first.status_code == second.status_code == 200
    assert first.json()["label_ids"] == ["UNREAD", "CATEGORY_UPDATES"]
    assert second.json()["label_ids"] == ["UNREAD", "CATEGORY_UPDATES"]


async def test_archive_missing_email_returns_404(client: AsyncClient) -> None:
    response = await client.post(f"{EMAILS}/999/archive")
    assert response.status_code == 404


async def test_delete_email(client: AsyncClient) -> None:
    created = await create_email(client)

    response = await client.delete(f"{EMAILS}/{created['id']}")

    assert response.status_code == 204
    assert (await client.get(f"{EMAILS}/{created['id']}")).status_code == 404


async def test_delete_missing_email_returns_404(client: AsyncClient) -> None:
    response = await client.delete(f"{EMAILS}/999")
    assert response.status_code == 404
