from datetime import UTC, datetime
from enum import StrEnum
from typing import Self
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.modules.email_processing.normalization import (
    normalize_keyword,
    normalize_sender,
)

# Gmail label names are at most 225 characters.
LABEL_MAX_LENGTH = 225
SIGNAL_MAX_LENGTH = 254
PRIORITY_MAX = 10_000


class EmailField(StrEnum):
    """Parts of an email that classifiers can inspect."""

    SENDER = "sender"  # real address of the From header, never the display name
    SUBJECT = "subject"
    BODY = "body"  # plain text built from the parts' `data`


class SignalType(StrEnum):
    SENDER = "sender"  # "a@b.com": that address; "b.com": the domain and subdomains
    TEXT = "text"  # whole word or phrase in the subject or the body


class SignalStrength(StrEnum):
    STRONG = "strong"  # enough on its own
    WEAK = "weak"  # enough in the subject; elsewhere it needs another weak signal


class SignalRef(BaseModel):
    """Identifies a signal inside a group: its type and normalized value."""

    model_config = ConfigDict(frozen=True)

    type: SignalType
    value: str = Field(max_length=SIGNAL_MAX_LENGTH)

    @model_validator(mode="after")
    def _valid_value(self) -> Self:
        # Messages never include the value: it may be somebody's address.
        if self.type == SignalType.SENDER and normalize_sender(self.value) is None:
            raise ValueError("a sender must be an address (a@b.com) or a domain")
        if not 0 < len(self.normalized) <= SIGNAL_MAX_LENGTH:
            raise ValueError("the text of a signal is empty or too long")
        return self

    @field_validator("value")
    @classmethod
    def _strip(cls, value: str) -> str:
        return value.strip()

    @property
    def normalized(self) -> str:
        """What the classifier compares; unique per group and type."""
        if self.type == SignalType.SENDER:
            return normalize_sender(self.value) or ""
        return normalize_keyword(self.value)

    @property
    def key(self) -> tuple[SignalType, str]:
        return self.type, self.normalized


class Signal(SignalRef):
    strength: SignalStrength


class EmailContent(BaseModel):
    """Email ready for the classifiers: everything already as plain text."""

    gmail_id: str
    sender: str = ""  # address only, lowercase; "" if missing or ambiguous
    subject: str = ""
    body: str = ""

    def get(self, field: EmailField) -> str:
        return getattr(self, field.value)


class KeywordMatch(BaseModel):
    """A signal found in the email, and where (stored in triage_results)."""

    keyword: str  # the signal's value
    field: EmailField
    count: int
    # None in results stored before signals had type and strength.
    type: SignalType | None = None
    strength: SignalStrength | None = None


class ClassificationResult(BaseModel):
    label: str
    classifier: str
    score: float
    matches: list[KeywordMatch] = []
    rule_id: int | None = None  # keyword_rule_groups.id of the rule that matched


class ProcessingResult(BaseModel):
    gmail_id: str
    content: EmailContent
    classifications: list[ClassificationResult] = []

    @property
    def labels(self) -> list[str]:
        return [result.label for result in self.classifications]


# --- Triage: keyword rules first, the classification agent for the rest -------------


class TriageAction(StrEnum):
    """Where the email ends up after being labelled."""

    # Every triaged email leaves the inbox: both mean "its label and archived".
    KEEP = "keep"
    ARCHIVE = "archive"
    SPAM = "spam"
    TRASH = "trash"  # pending-trash label; the user confirms the real deletion


class DecisionSource(StrEnum):
    KEYWORD = "keyword"
    AGENT = "agent"
    NONE = "none"  # no rule matched and no agent: nothing was decided


class TriageStatus(StrEnum):
    """What happened to one email in one run (triage_results.status)."""

    APPLIED = "applied"  # changes written to Gmail
    DRY_RUN = "dry_run"  # decision taken; the changes were only planned
    # Only in old rows: unmatched emails are now `needs_review`, source `none`.
    NO_MATCH = "no_match"
    NEEDS_REVIEW = "needs_review"  # only the review label, and archived
    FAILED = "failed"  # reading, classifying or applying failed


class AgentClassification(BaseModel):
    """Structured output of the classification agent (see AGENT_OUTPUT_SCHEMA)."""

    category: str | None = None
    action: TriageAction = TriageAction.KEEP
    mark_as_read: bool = False
    confidence: float = Field(ge=0.0, le=1.0)
    reasoning: str = ""

    @field_validator("category")
    @classmethod
    def _blank_is_none(cls, category: str | None) -> str | None:
        return category.strip() or None if category is not None else None


class TriageDecision(AgentClassification):
    source: DecisionSource


class TriageOutcome(BaseModel):
    """What happened to one email; label names, not ids, for readable logs/API.

    In a dry run the label lists are the changes that WOULD have been made.
    """

    gmail_id: str
    status: TriageStatus
    dry_run: bool
    decision: TriageDecision | None = None
    category: str | None = None  # canonical spelling of the applied category
    classification: ClassificationResult | None = None  # the keyword rule that won
    added_labels: list[str] = []
    removed_labels: list[str] = []
    labels_to_create: list[str] = []
    run_id: str | None = None  # agent run (logs/agents.jsonl); None without agent
    error: str | None = None

    @property
    def needs_review(self) -> bool:
        return self.status == TriageStatus.NEEDS_REVIEW


# --- Keyword change proposals (from agents, applied only after user approval) -------


class ProposalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class KeywordChangeRequest(BaseModel):
    """Change to one rule: add and/or remove signals. An unknown label creates a rule.

    Adding a signal the rule already has only updates its strength.
    """

    label: str = Field(min_length=1)
    add: list[Signal] = []
    remove: list[SignalRef] = []
    reason: str = ""

    @field_validator("label")
    @classmethod
    def _strip_label(cls, label: str) -> str:
        return label.strip()

    @model_validator(mode="after")
    def _not_empty(self) -> "KeywordChangeRequest":
        if not self.add and not self.remove:
            raise ValueError("a change must add or remove at least one signal")
        return self


class KeywordChangeProposal(KeywordChangeRequest):
    id: str = Field(default_factory=lambda: uuid4().hex)
    proposed_by: str
    status: ProposalStatus = ProposalStatus.PENDING
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    resolved_at: datetime | None = None


# --- Keyword rule groups (API) -------------------------------------------------------


def _clean_label(label: str) -> str:
    label = label.strip()
    if not label:
        raise ValueError("label must not be empty")
    return label


PRIORITY_DESCRIPTION = "Lower numbers go first; ties are resolved by group id."


class KeywordGroupCreate(BaseModel):
    """A new group. Without signals it must be created inactive."""

    label: str = Field(max_length=LABEL_MAX_LENGTH)
    priority: int | None = Field(
        default=None,
        ge=1,
        le=PRIORITY_MAX,
        description=f"{PRIORITY_DESCRIPTION} Omitted: after the existing groups.",
    )
    is_active: bool = True
    signals: list[Signal] = []

    @field_validator("label")
    @classmethod
    def _label(cls, label: str) -> str:
        return _clean_label(label)


class KeywordGroupUpdate(BaseModel):
    """Partial update: only the fields sent are changed."""

    label: str | None = Field(default=None, max_length=LABEL_MAX_LENGTH)
    priority: int | None = Field(
        default=None, ge=1, le=PRIORITY_MAX, description=PRIORITY_DESCRIPTION
    )
    is_active: bool | None = None

    @field_validator("label")
    @classmethod
    def _label(cls, label: str | None) -> str | None:
        return None if label is None else _clean_label(label)


class SignalsAdd(BaseModel):
    signals: list[Signal] = Field(min_length=1)


class SignalRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    type: SignalType
    strength: SignalStrength
    value: str
    normalized_value: str
    created_at: datetime


class KeywordGroupRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    label: str
    priority: int
    is_active: bool
    signals: list[SignalRead]
    created_at: datetime
    updated_at: datetime


# --- Triage runs and results (API) -----------------------------------------------------


class TriageRunRequest(BaseModel):
    limit: int = Field(
        default=20, ge=1, le=100, description="Maximum number of emails to PROCESS."
    )
    query: str | None = Field(default=None, description="Gmail search syntax.")
    labels: list[str] = ["INBOX"]
    dry_run: bool = Field(
        default=True,
        description="Only plan the changes. Forced while "
        "EMAIL_TRIAGE_APPLY_KEYWORD_ACTIONS is false.",
    )
    reprocess: bool = Field(
        default=False, description="Also process emails already applied in Gmail."
    )


class TriageRunSummary(BaseModel):
    examined: int = 0  # message references read from Gmail
    processed: int = 0  # matched + no_match + failed (what `limit` counts)
    skipped: int = 0  # already applied, or gone from the label; not stored
    matched: int = 0
    no_match: int = 0  # sent to review: no rule matched
    failed: int = 0


class TriageResultRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    created_at: datetime
    batch_id: str
    run_id: str | None
    gmail_id: str
    thread_id: str | None
    sender: str | None
    subject: str | None
    email_date: datetime | None
    source: DecisionSource
    status: TriageStatus
    dry_run: bool
    category: str | None
    rule_group_id: int | None
    matched_keywords: list[KeywordMatch]
    score: float | None
    action: TriageAction | None
    mark_as_read: bool
    confidence: float | None
    reasoning: str | None
    added_labels: list[str]
    removed_labels: list[str]
    labels_to_create: list[str]
    error: str | None


class TriageRunReport(BaseModel):
    batch_id: str
    requested_dry_run: bool
    dry_run: bool  # what actually happened
    dry_run_forced: bool  # requested a real run, but the setting forbids it
    summary: TriageRunSummary
    skipped_gmail_ids: list[str] = []
    results: list[TriageResultRead] = []


class TriageResultFilters(BaseModel):
    status: TriageStatus | None = None
    source: DecisionSource | None = None
    category: str | None = None  # case-insensitive
    dry_run: bool | None = None
    batch_id: str | None = None
    gmail_id: str | None = None
    date_from: datetime | None = None  # created_at >= date_from
    date_to: datetime | None = None  # created_at < date_to


class TriageResultPage(BaseModel):
    items: list[TriageResultRead]
    total: int
    offset: int
    limit: int
