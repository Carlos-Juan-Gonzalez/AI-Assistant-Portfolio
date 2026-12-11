from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, IdTimestampMixin


class Email(IdTimestampMixin, Base):
    __tablename__ = "emails"

    # `id` (from the mixin) is the internal PK; the Gmail id goes in `gmail_id`.
    gmail_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    thread_id: Mapped[str] = mapped_column(String(64), index=True)
    label_ids: Mapped[list[str]] = mapped_column(ARRAY(String(64)), default=list)
    snippet: Mapped[str | None] = mapped_column(Text)

    # Headers from payload.headers (raw value as received).
    sender: Mapped[str | None] = mapped_column(Text)  # "From" header
    to: Mapped[str | None] = mapped_column(Text)
    cc: Mapped[str | None] = mapped_column(Text)
    subject: Mapped[str | None] = mapped_column(Text)
    date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    message_id: Mapped[str | None] = mapped_column(Text, index=True)  # "Message-ID"

    parts: Mapped[list["EmailPart"]] = relationship(
        back_populates="email",
        cascade="all, delete-orphan",
        order_by="EmailPart.id",
        lazy="selectin",  # eager load: implicit lazy loading does not work with async
    )


class EmailPart(IdTimestampMixin, Base):
    __tablename__ = "email_parts"

    email_id: Mapped[int] = mapped_column(
        ForeignKey("emails.id", ondelete="CASCADE"), index=True
    )
    mime_type: Mapped[str] = mapped_column(String(255))
    data: Mapped[str | None] = mapped_column(Text)  # body.data (base64url, not decoded)

    email: Mapped[Email] = relationship(back_populates="parts")
