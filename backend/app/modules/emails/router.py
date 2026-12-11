import base64
from collections.abc import Sequence
from typing import Annotated

from fastapi import APIRouter, Query, status

from app.modules.emails.deps import EmailServiceDep
from app.modules.emails.models import Email
from app.modules.emails.repository import GmailCategory
from app.modules.emails.schemas import (
    EmailBase,
    EmailCategoryUpdate,
    EmailCreate,
    EmailRead,
)

router = APIRouter(prefix="/emails", tags=["emails"])


# --- Gmail (live) -------------------------------------------------------------------
# Declared before /{email_id} so that "gmail" is not parsed as an id.


@router.get("/gmail/messages", response_model=list[EmailBase])
async def list_gmail_messages(
    service: EmailServiceDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 10,
    query: Annotated[str | None, Query(description="Gmail search syntax")] = None,
    label: Annotated[list[str], Query()] = ["INBOX"],  # noqa: B006 - FastAPI copies it
) -> list[EmailBase]:
    return await service.list_gmail_messages(query=query, label_ids=label, limit=limit)


@router.get("/gmail/messages/{gmail_id}", response_model=EmailCreate)
async def read_gmail_message(gmail_id: str, service: EmailServiceDep) -> EmailCreate:
    message = await service.read_gmail_message(gmail_id)

    # FOR DEV TEST: decode text/plain parts (base64url) so they are readable from curl.
    # Other parts (text/html, ...) are returned exactly as Gmail sends them.
    for part in message.parts:
        if part.mime_type == "text/plain" and part.data:
            padded = part.data + "=" * (-len(part.data) % 4)
            part.data = base64.urlsafe_b64decode(padded).decode("utf-8", errors="replace")

    return message


@router.delete("/gmail/messages/{gmail_id}", status_code=status.HTTP_204_NO_CONTENT)
async def trash_gmail_message(gmail_id: str, service: EmailServiceDep) -> None:
    """Move the message to Gmail trash (recoverable for 30 days)."""
    await service.trash_gmail_message(gmail_id)


# --- Local database ----------------------------------------------------------------


@router.post("", response_model=EmailRead, status_code=status.HTTP_201_CREATED)
async def create_email(data: EmailCreate, service: EmailServiceDep) -> Email:
    return await service.create(data)


@router.get("", response_model=list[EmailRead])
async def list_emails(
    service: EmailServiceDep,
    category: GmailCategory | None = None,
    offset: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> Sequence[Email]:
    return await service.list_emails(category=category, offset=offset, limit=limit)


@router.get("/{email_id}", response_model=EmailRead)
async def get_email(email_id: int, service: EmailServiceDep) -> Email:
    return await service.get(email_id)


@router.patch("/{email_id}/category", response_model=EmailRead)
async def change_category(
    email_id: int, data: EmailCategoryUpdate, service: EmailServiceDep
) -> Email:
    return await service.change_category(email_id, data.category)


@router.post("/{email_id}/archive", response_model=EmailRead)
async def archive_email(email_id: int, service: EmailServiceDep) -> Email:
    return await service.archive(email_id)


@router.delete("/{email_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_email(email_id: int, service: EmailServiceDep) -> None:
    await service.delete(email_id)
