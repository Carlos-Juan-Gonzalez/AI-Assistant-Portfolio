"""Keyword rules and triage history in PostgreSQL."""

from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
    true,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, IdTimestampMixin
from app.modules.email_processing.classifiers.keyword import normalize_keyword
from app.modules.email_processing.schemas import (
    KEYWORD_MAX_LENGTH,
    LABEL_MAX_LENGTH,
    DecisionSource,
    TriageAction,
    TriageStatus,
)

# Constraint names the repositories translate into domain errors.
UQ_GROUP_LABEL = "uq_keyword_rule_groups_lower_label"
UQ_GROUP_KEYWORD = "uq_keyword_rule_keywords_group_id_normalized_keyword"


def _in(column: str, values: type[Any]) -> str:
    allowed = ", ".join(f"'{member.value}'" for member in values)
    return f"{column} IN ({allowed})"


class KeywordRuleGroup(IdTimestampMixin, Base):
    """One keyword rule: emails matching it get `label` in Gmail."""

    __tablename__ = "keyword_rule_groups"
    __table_args__ = (
        CheckConstraint("min_matches >= 1", name="min_matches_positive"),
        CheckConstraint("cardinality(fields) >= 1", name="fields_not_empty"),
    )

    # Unique ignoring case, as Gmail label names (functional index below).
    label: Mapped[str] = mapped_column(String(LABEL_MAX_LENGTH))
    # EmailField values: "subject", "body".
    fields: Mapped[list[str]] = mapped_column(ARRAY(String(16)))
    min_matches: Mapped[int] = mapped_column(default=1)
    # Inactive groups are ignored by triage; an empty group is always inactive.
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=true()
    )

    keywords: Mapped[list["KeywordRuleKeyword"]] = relationship(
        back_populates="group",
        cascade="all, delete-orphan",
        order_by="KeywordRuleKeyword.id",
        lazy="selectin",  # eager load: implicit lazy loading does not work with async
    )


Index(UQ_GROUP_LABEL, func.lower(KeywordRuleGroup.label), unique=True)


class KeywordRuleKeyword(IdTimestampMixin, Base):
    __tablename__ = "keyword_rule_keywords"
    __table_args__ = (
        UniqueConstraint("group_id", "normalized_keyword", name=UQ_GROUP_KEYWORD),
    )

    group_id: Mapped[int] = mapped_column(
        ForeignKey("keyword_rule_groups.id", ondelete="CASCADE"), index=True
    )
    keyword: Mapped[str] = mapped_column(String(KEYWORD_MAX_LENGTH))  # as typed
    # normalize_keyword(keyword): what the classifier matches; unique per group.
    normalized_keyword: Mapped[str] = mapped_column(String(KEYWORD_MAX_LENGTH))

    group: Mapped[KeywordRuleGroup] = relationship(back_populates="keywords")

    @classmethod
    def from_text(cls, keyword: str) -> "KeywordRuleKeyword":
        keyword = keyword.strip()
        return cls(keyword=keyword, normalized_keyword=normalize_keyword(keyword))


class TriageResult(IdTimestampMixin, Base):
    """One email in one triage run (history: a new row per run, never updated).

    `created_at` is the date of the result. In a dry run the label columns are
    the changes that WOULD have been made.
    """

    __tablename__ = "triage_results"
    __table_args__ = (
        CheckConstraint(_in("status", TriageStatus), name="status_valid"),
        CheckConstraint(_in("source", DecisionSource), name="source_valid"),
        CheckConstraint(
            "action IS NULL OR " + _in("action", TriageAction), name="action_valid"
        ),
        # "Already applied in Gmail?" lookups; also serves queries by gmail_id.
        Index(
            "ix_triage_results_gmail_id_dry_run_status", "gmail_id", "dry_run", "status"
        ),
        Index("ix_triage_results_created_at", "created_at"),
    )

    batch_id: Mapped[str] = mapped_column(String(32), index=True)
    run_id: Mapped[str | None] = mapped_column(String(32), index=True)  # agent runs

    # Email (untrusted content: escaped wherever it is shown, never logged).
    gmail_id: Mapped[str] = mapped_column(String(64))
    thread_id: Mapped[str | None] = mapped_column(String(64))
    sender: Mapped[str | None] = mapped_column(Text)
    subject: Mapped[str | None] = mapped_column(Text)
    email_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Decision.
    source: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), index=True)
    dry_run: Mapped[bool] = mapped_column(Boolean)
    category: Mapped[str | None] = mapped_column(String(LABEL_MAX_LENGTH))
    rule_group_id: Mapped[int | None] = mapped_column(
        ForeignKey("keyword_rule_groups.id", ondelete="SET NULL")
    )
    # [{"keyword", "field", "count"}] of the winning rule.
    matched_keywords: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    score: Mapped[float | None] = mapped_column(Float)
    action: Mapped[str | None] = mapped_column(String(16))
    mark_as_read: Mapped[bool] = mapped_column(Boolean, default=False)
    confidence: Mapped[float | None] = mapped_column(Float)
    reasoning: Mapped[str | None] = mapped_column(Text)

    # Gmail changes (label names; system labels by id: INBOX, UNREAD...).
    added_labels: Mapped[list[str]] = mapped_column(
        ARRAY(String(LABEL_MAX_LENGTH)), default=list
    )
    removed_labels: Mapped[list[str]] = mapped_column(
        ARRAY(String(LABEL_MAX_LENGTH)), default=list
    )
    labels_to_create: Mapped[list[str]] = mapped_column(
        ARRAY(String(LABEL_MAX_LENGTH)), default=list
    )
    error: Mapped[str | None] = mapped_column(Text)
