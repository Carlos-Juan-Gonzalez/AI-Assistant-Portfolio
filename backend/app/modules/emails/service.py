import asyncio
from collections.abc import Iterable, Sequence

from sqlalchemy.exc import IntegrityError

from app.integrations.gmail.client import GmailClient, GmailReader
from app.modules.emails.exceptions import EmailAlreadyExists, EmailNotFound
from app.modules.emails.models import Email, EmailPart
from app.modules.emails.repository import EmailRepository, GmailCategory
from app.modules.emails.schemas import EmailBase, EmailCreate

INBOX_LABEL = "INBOX"
CATEGORY_PREFIX = "CATEGORY_"
SUMMARY_HEADERS = ("From", "To", "Cc", "Subject", "Date", "Message-ID")
# Maximum concurrent Gmail requests when fetching the details of a listing.
GMAIL_CONCURRENCY = 10


async def read_gmail_message(gmail: GmailReader, gmail_id: str) -> EmailCreate:
    """Full Gmail message (with parts) as EmailCreate. Only reads Gmail."""
    return EmailCreate.from_gmail(await gmail.get_message(gmail_id, format="full"))


class EmailService:
    """Business rules for emails.

    Unprefixed methods work on the local database; the `*_gmail_*` ones
    talk to Gmail through GmailClient.
    """

    def __init__(self, repository: EmailRepository, gmail: GmailClient) -> None:
        self._repository = repository
        self._gmail = gmail

    # --- Gmail -------------------------------------------------------------------

    async def list_gmail_messages(
        self,
        *,
        query: str | None = None,
        label_ids: Iterable[str] = (INBOX_LABEL,),
        limit: int = 10,
    ) -> list[EmailBase]:
        """Latest Gmail messages (headers and snippet, no body), newest first."""
        refs = [
            ref
            async for ref in self._gmail.iter_messages(
                query=query, label_ids=label_ids, limit=limit, page_size=min(limit, 500)
            )
        ]
        semaphore = asyncio.Semaphore(GMAIL_CONCURRENCY)

        async def fetch(message_id: str) -> EmailBase:
            async with semaphore:
                raw = await self._gmail.get_message(
                    message_id, format="metadata", metadata_headers=SUMMARY_HEADERS
                )
            return EmailBase(**EmailCreate.from_gmail(raw).model_dump(exclude={"parts"}))

        return list(await asyncio.gather(*(fetch(ref.id) for ref in refs)))

    async def read_gmail_message(self, gmail_id: str) -> EmailCreate:
        """Full Gmail message (with parts), without storing it."""
        return await read_gmail_message(self._gmail, gmail_id)

    async def trash_gmail_message(self, gmail_id: str) -> None:
        """Move the message to Gmail trash and mirror its labels on the local copy."""
        updated = await self._gmail.trash(gmail_id)
        local = await self._repository.get_by_gmail_id(gmail_id)
        if local is not None and "labelIds" in updated:
            await self._update_labels(local.id, list(updated["labelIds"]))

    # --- Local database -------------------------------------------------------------

    async def get(self, email_id: int) -> Email:
        email = await self._repository.get(email_id)
        if email is None:
            raise EmailNotFound(email_id)
        return email

    async def create(self, data: EmailCreate) -> Email:
        if await self._repository.get_by_gmail_id(data.gmail_id) is not None:
            raise EmailAlreadyExists(data.gmail_id)

        email = Email(
            **data.model_dump(exclude={"parts"}),
            parts=[EmailPart(**part.model_dump()) for part in data.parts],
        )
        try:
            return await self._repository.create(email)
        except IntegrityError as exc:
            # Another request inserted it between the check and the INSERT.
            raise EmailAlreadyExists(data.gmail_id) from exc

    async def list_emails(
        self,
        *,
        category: GmailCategory | None = None,
        offset: int = 0,
        limit: int = 100,
    ) -> Sequence[Email]:
        if category is not None:
            return await self._repository.list_by_category(
                category, offset=offset, limit=limit
            )
        return await self._repository.list(offset=offset, limit=limit)

    async def change_category(self, email_id: int, category: GmailCategory) -> Email:
        """An email belongs to a single category: replaces any existing one."""
        email = await self.get(email_id)
        labels = [
            label for label in email.label_ids if not label.startswith(CATEGORY_PREFIX)
        ]
        labels.append(category.value)
        return await self._update_labels(email_id, labels)

    async def archive(self, email_id: int) -> Email:
        """Archive = remove the INBOX label (as Gmail does). Idempotent."""
        email = await self.get(email_id)
        if INBOX_LABEL not in email.label_ids:
            return email
        labels = [label for label in email.label_ids if label != INBOX_LABEL]
        return await self._update_labels(email_id, labels)

    async def delete(self, email_id: int) -> None:
        if not await self._repository.delete(email_id):
            raise EmailNotFound(email_id)

    async def _update_labels(self, email_id: int, labels: list[str]) -> Email:
        # Assign a new list: SQLAlchemy does not detect in-place ARRAY mutations.
        email = await self._repository.update(email_id, {"label_ids": labels})
        if email is None:  # deleted between the read and the write
            raise EmailNotFound(email_id)
        return email
