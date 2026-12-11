from collections.abc import Sequence
from enum import StrEnum

from sqlalchemy import select

from app.db.base_repository import BaseRepository
from app.modules.emails.models import Email


class GmailCategory(StrEnum):
    """Gmail inbox tabs; they arrive as labels inside `labelIds`."""

    PERSONAL = "CATEGORY_PERSONAL"
    SOCIAL = "CATEGORY_SOCIAL"
    PROMOTIONS = "CATEGORY_PROMOTIONS"
    UPDATES = "CATEGORY_UPDATES"
    FORUMS = "CATEGORY_FORUMS"


class EmailRepository(BaseRepository[Email]):
    model = Email

    async def get_by_gmail_id(self, gmail_id: str) -> Email | None:
        stmt = select(Email).where(Email.gmail_id == gmail_id)
        async with self._session_factory() as session:
            return await session.scalar(stmt)

    async def list_by_category(
        self,
        category: GmailCategory,
        *,
        offset: int = 0,
        limit: int = 100,
    ) -> Sequence[Email]:
        stmt = (
            select(Email)
            .where(Email.label_ids.contains([category.value]))
            .order_by(Email.date.desc().nulls_last(), Email.id.desc())
            .offset(offset)
            .limit(limit)
        )
        async with self._session_factory() as session:
            return (await session.scalars(stmt)).all()
