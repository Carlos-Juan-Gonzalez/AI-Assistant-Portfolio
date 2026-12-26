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
    text,
    true,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, IdTimestampMixin
from app.modules.email_processing.schemas import (
    LABEL_MAX_LENGTH,
    SIGNAL_MAX_LENGTH,
    DecisionSource,
    DecisionStatus,
    PendingReason,
    Signal,
    SignalStrength,
    SignalType,
    TriageAction,
    TriageStatus,
)

# Constraint names the repositories translate into domain errors.
UQ_GROUP_LABEL = "uq_keyword_rule_groups_lower_label"
UQ_GROUP_SIGNAL = "uq_keyword_rule_signals_group_id_type_normalized_value"


def _in(column: str, values: type[Any]) -> str:
    allowed = ", ".join(f"'{member.value}'" for member in values)
    return f"{column} IN ({allowed})"


class KeywordRuleGroup(IdTimestampMixin, Base):
    """One keyword rule: emails matching it get `label` in Gmail."""

    __tablename__ = "keyword_rule_groups"
    __table_args__ = (CheckConstraint("priority >= 1", name="priority_positive"),)

    # Unique ignoring case, as Gmail label names (functional index below).
    label: Mapped[str] = mapped_column(String(LABEL_MAX_LENGTH))
    # Lower numbers go first; ties are resolved by id.
    priority: Mapped[int]
    # Inactive groups are ignored by triage; an empty group is always inactive.
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=true()
    )

    signals: Mapped[list["KeywordRuleSignal"]] = relationship(
        back_populates="group",
        cascade="all, delete-orphan",
        order_by="KeywordRuleSignal.id",
        lazy="selectin",  # eager load: implicit lazy loading does not work with async
    )


Index(UQ_GROUP_LABEL, func.lower(KeywordRuleGroup.label), unique=True)


class KeywordRuleSignal(IdTimestampMixin, Base):
    __tablename__ = "keyword_rule_signals"
    __table_args__ = (
        UniqueConstraint("group_id", "type", "normalized_value", name=UQ_GROUP_SIGNAL),
        CheckConstraint(_in("type", SignalType), name="type_valid"),
        CheckConstraint(_in("strength", SignalStrength), name="strength_valid"),
    )

    group_id: Mapped[int] = mapped_column(
        ForeignKey("keyword_rule_groups.id", ondelete="CASCADE"), index=True
    )
    type: Mapped[str] = mapped_column(String(16))
    strength: Mapped[str] = mapped_column(String(16))
    value: Mapped[str] = mapped_column(String(SIGNAL_MAX_LENGTH))  # as typed
    # Signal.normalized: what the classifier compares; unique per group and type.
    normalized_value: Mapped[str] = mapped_column(String(SIGNAL_MAX_LENGTH))

    group: Mapped[KeywordRuleGroup] = relationship(back_populates="signals")

    @classmethod
    def from_signal(cls, signal: Signal) -> "KeywordRuleSignal":
        return cls(
            type=signal.type.value,
            strength=signal.strength.value,
            value=signal.value,
            normalized_value=signal.normalized,
        )

    def to_signal(self) -> Signal:
        return Signal(
            type=SignalType(self.type),
            strength=SignalStrength(self.strength),
            value=self.value,
        )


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
    # Historical id, no foreign key: it is kept after the group is deleted.
    rule_group_id: Mapped[int | None]
    # KeywordMatch list of the winning rule; rows from before signals existed
    # have no "type" nor "strength".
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
    # GuardrailSignal list (what was found and where, never the text).
    guardrail_signals: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default=text("'[]'::jsonb")
    )
    error: Mapped[str | None] = mapped_column(Text)


UQ_PENDING_EMAIL = "uq_triage_decisions_pending_gmail_id"


class PendingDecision(IdTimestampMixin, Base):
    """A question the agent left for the user, and its answer.

    Basic data of the email only, as in triage_results: never its content.
    """

    __tablename__ = "triage_decisions"
    __table_args__ = (
        CheckConstraint(_in("status", DecisionStatus), name="status_valid"),
        CheckConstraint(_in("reason", PendingReason), name="reason_valid"),
        CheckConstraint(
            "action IS NULL OR " + _in("action", TriageAction), name="action_valid"
        ),
        CheckConstraint(
            "resolution_action IS NULL OR " + _in("resolution_action", TriageAction),
            name="resolution_action_valid",
        ),
        CheckConstraint(
            "(status = 'resolved') = (resolved_at IS NOT NULL)", name="resolved_at_set"
        ),
        # At most one open question per email.
        Index(
            UQ_PENDING_EMAIL,
            "gmail_id",
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
        Index("ix_triage_decisions_status_created_at", "status", "created_at"),
    )

    result_id: Mapped[int] = mapped_column(
        ForeignKey("triage_results.id", ondelete="CASCADE"), index=True
    )
    run_id: Mapped[str | None] = mapped_column(String(32), index=True)
    dry_run: Mapped[bool]  # of the result the question comes from

    gmail_id: Mapped[str] = mapped_column(String(64))
    thread_id: Mapped[str | None] = mapped_column(String(64))
    sender: Mapped[str | None] = mapped_column(Text)
    subject: Mapped[str | None] = mapped_column(Text)
    email_date: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    status: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str] = mapped_column(String(32))
    question: Mapped[str] = mapped_column(Text)
    # Suggestion list: category and action.
    suggestions: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    confidence: Mapped[float | None] = mapped_column(Float)
    reasoning: Mapped[str | None] = mapped_column(Text)
    category: Mapped[str | None] = mapped_column(String(LABEL_MAX_LENGTH))
    action: Mapped[str | None] = mapped_column(String(16))

    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolution_category: Mapped[str | None] = mapped_column(String(LABEL_MAX_LENGTH))
    resolution_action: Mapped[str | None] = mapped_column(String(16))
    resolution_mark_as_read: Mapped[bool | None]
    resolution_dry_run: Mapped[bool | None]
    resolution_result_id: Mapped[int | None] = mapped_column(
        ForeignKey("triage_results.id", ondelete="SET NULL")
    )
