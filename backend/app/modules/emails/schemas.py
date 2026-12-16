from datetime import datetime
from email.utils import parsedate_to_datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from app.modules.emails.repository import GmailCategory


class EmailPartBase(BaseModel):
    mime_type: str
    data: str | None = None


class EmailPartCreate(EmailPartBase):
    pass


class EmailPartRead(EmailPartBase):
    model_config = ConfigDict(from_attributes=True)

    id: int


class EmailBase(BaseModel):
    gmail_id: str
    thread_id: str
    label_ids: list[str] = []
    snippet: str | None = None
    sender: str | None = None
    to: str | None = None
    cc: str | None = None
    subject: str | None = None
    date: datetime | None = None
    message_id: str | None = None


def _leaf_parts(part: dict[str, Any]) -> list[dict[str, Any]]:
    """Leaves of the MIME tree, depth first, in message order.

    Gmail nests parts (multipart/mixed > multipart/alternative > text/plain...);
    only the leaves carry content. A single-part message is its own leaf
    (the body is in payload.body.data and there are no `parts`).
    """
    children = part.get("parts") or []
    if not children:
        return [part]
    return [leaf for child in children for leaf in _leaf_parts(child)]


class EmailCreate(EmailBase):
    parts: list[EmailPartCreate] = []

    @classmethod
    def from_gmail(cls, message: dict[str, Any]) -> "EmailCreate":
        """Build the schema from a Gmail API message (format=full)."""
        payload = message.get("payload", {})
        headers = {h["name"].lower(): h["value"] for h in payload.get("headers", [])}

        raw_date = headers.get("date")
        try:
            date = parsedate_to_datetime(raw_date) if raw_date else None
        except (TypeError, ValueError):
            date = None

        return cls(
            gmail_id=message["id"],
            thread_id=message["threadId"],
            label_ids=message.get("labelIds", []),
            snippet=message.get("snippet"),
            sender=headers.get("from"),
            to=headers.get("to"),
            cc=headers.get("cc"),
            subject=headers.get("subject"),
            date=date,
            message_id=headers.get("message-id"),
            parts=[
                EmailPartCreate(
                    mime_type=part.get("mimeType", ""),
                    data=part.get("body", {}).get("data"),
                )
                for part in _leaf_parts(payload)
            ]
            if payload
            else [],
        )


class EmailCategoryUpdate(BaseModel):
    category: GmailCategory


class EmailRead(EmailBase):
    model_config = ConfigDict(from_attributes=True)

    id: int
    created_at: datetime
    updated_at: datetime
    parts: list[EmailPartRead] = []
