from datetime import UTC, datetime
from enum import StrEnum
from uuid import uuid4

from pydantic import BaseModel, Field, field_validator, model_validator


class EmailField(StrEnum):
    """Parts of an email that classifiers can inspect."""

    SUBJECT = "subject"
    BODY = "body"  # plain text built from the parts' `data`


class EmailContent(BaseModel):
    """Email ready for the classifiers: everything already as plain text."""

    gmail_id: str
    subject: str = ""
    body: str = ""

    def get(self, field: EmailField) -> str:
        return getattr(self, field.value)


class KeywordMatch(BaseModel):
    keyword: str
    field: EmailField
    count: int


class ClassificationResult(BaseModel):
    label: str
    classifier: str
    score: float
    matches: list[KeywordMatch] = []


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

    KEEP = "keep"  # stays in the inbox
    ARCHIVE = "archive"
    SPAM = "spam"
    TRASH = "trash"  # pending-trash label; the user confirms the real deletion


class DecisionSource(StrEnum):
    KEYWORD = "keyword"
    AGENT = "agent"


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
    """What happened to one email; label names, not ids, for readable logs/API."""

    gmail_id: str
    decision: TriageDecision | None = None
    added_labels: list[str] = []
    removed_labels: list[str] = []
    needs_review: bool = False
    error: str | None = None


# --- Keyword change proposals (from agents, applied only after user approval) -------


class ProposalStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"


class KeywordChangeRequest(BaseModel):
    """Change to one rule: add and/or remove keywords. An unknown label creates a rule."""

    label: str = Field(min_length=1)
    add: list[str] = []
    remove: list[str] = []
    reason: str = ""

    @field_validator("label")
    @classmethod
    def _strip_label(cls, label: str) -> str:
        return label.strip()

    @field_validator("add", "remove")
    @classmethod
    def _strip_keywords(cls, keywords: list[str]) -> list[str]:
        return [kw.strip() for kw in keywords if kw.strip()]

    @model_validator(mode="after")
    def _not_empty(self) -> "KeywordChangeRequest":
        if not self.add and not self.remove:
            raise ValueError("a change must add or remove at least one keyword")
        return self


class KeywordChangeProposal(KeywordChangeRequest):
    id: str = Field(default_factory=lambda: uuid4().hex)
    proposed_by: str
    status: ProposalStatus = ProposalStatus.PENDING
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    resolved_at: datetime | None = None
