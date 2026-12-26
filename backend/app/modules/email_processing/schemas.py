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
    GUARDRAIL = "guardrail"  # quarantined before reaching the agent
    USER = "user"  # the user's answer to a pending decision
    NONE = "none"  # no rule matched and the agent did not run


class TriageStatus(StrEnum):
    """What happened to one email in one run (triage_results.status)."""

    APPLIED = "applied"  # changes written to Gmail
    DRY_RUN = "dry_run"  # decision taken; the changes were only planned
    # Only in old rows: unmatched emails are now `needs_review`, source `none`.
    NO_MATCH = "no_match"
    NEEDS_REVIEW = "needs_review"  # only the review label, and archived
    QUARANTINED = "quarantined"  # only the quarantine label, and archived
    FAILED = "failed"  # reading, classifying or applying failed


class GuardrailSignalCode(StrEnum):
    """What a guardrail found. Never carries the text of the email."""

    INSTRUCTIONS = "instructions"  # orders aimed at an AI
    ROLE_MARKER = "role_marker"  # "system:", <|...|>, [INST]...
    TOOL_MENTION = "tool_mention"  # the agent or its tools
    OUTPUT_DICTATION = "output_dictation"  # a given category, action, confidence
    # Hidden text: only context for the others, never a reason on its own.
    INVISIBLE_CHARACTERS = "invisible_characters"
    HIDDEN_CSS = "hidden_css"  # display:none and the like
    HIDDEN_FONT_SIZE = "hidden_font_size"
    HIDDEN_COLOR = "hidden_color"  # same colour as the background

    ENCODED_BLOCK = "encoded_block"


class GuardrailField(StrEnum):
    SENDER = "sender"  # the whole From header, display name included
    RECIPIENTS = "recipients"
    SUBJECT = "subject"
    TEXT = "text"  # plain text parts
    HTML = "html"


class GuardrailSignal(BaseModel):
    """Stored in triage_results.guardrail_signals."""

    model_config = ConfigDict(frozen=True)

    code: GuardrailSignalCode
    field: GuardrailField
    count: int


class AgentVerdict(StrEnum):
    DECIDE = "decide"
    ASK_USER = "ask_user"


class AskReason(StrEnum):
    UNCERTAIN = "uncertain"
    MANIPULATION_SUSPECTED = "manipulation_suspected"


QUESTION_MAX_LENGTH = 500
REASONING_MAX_LENGTH = 1000
MAX_SUGGESTIONS = 3


def _model_text(text: str, limit: int) -> str:
    """Text written by the model, as PostgreSQL can store it."""
    return text.replace("\x00", "").strip()[:limit]


class Suggestion(BaseModel):
    """An answer the user could give to a pending decision."""

    model_config = ConfigDict(frozen=True)

    category: str | None = None
    action: TriageAction = TriageAction.KEEP

    @field_validator("category")
    @classmethod
    def _category(cls, category: str | None) -> str | None:
        return _model_text(category or "", LABEL_MAX_LENGTH) or None


class AgentClassification(BaseModel):
    """Structured output of the classification agent (see AGENT_OUTPUT_SCHEMA)."""

    outcome: AgentVerdict = AgentVerdict.DECIDE
    # Suspected manipulation goes to the user whatever the other fields say.
    ask_reason: AskReason | None = None
    question: str = ""
    suggestions: list[Suggestion] = []
    category: str | None = None
    action: TriageAction = TriageAction.KEEP
    mark_as_read: bool = False
    confidence: float = Field(ge=0.0, le=1.0)
    reasoning: str = ""

    @field_validator("category")
    @classmethod
    def _blank_is_none(cls, category: str | None) -> str | None:
        return _model_text(category or "", LABEL_MAX_LENGTH) or None

    @field_validator("question")
    @classmethod
    def _question(cls, question: str) -> str:
        return _model_text(question, QUESTION_MAX_LENGTH)

    @field_validator("reasoning")
    @classmethod
    def _reasoning(cls, reasoning: str) -> str:
        return _model_text(reasoning, REASONING_MAX_LENGTH)

    @field_validator("suggestions")
    @classmethod
    def _few(cls, suggestions: list[Suggestion]) -> list[Suggestion]:
        return suggestions[:MAX_SUGGESTIONS]


class TriageDecision(AgentClassification):
    source: DecisionSource


class PendingReason(StrEnum):
    """Why the user has to decide (triage_decisions.reason)."""

    UNCERTAIN = "uncertain"  # the agent says it does not know
    LOW_CONFIDENCE = "low_confidence"
    UNKNOWN_CATEGORY = "unknown_category"
    MANIPULATION_SUSPECTED = "manipulation_suspected"
    APPROVAL_REQUIRED = "approval_required"  # the action always needs the user


class PendingQuestion(BaseModel):
    """What the user is asked about an email the agent did not settle."""

    reason: PendingReason
    question: str
    suggestions: list[Suggestion] = []


class TriageOutcome(BaseModel):
    """What happened to one email; label names, not ids, for readable logs/API.

    In a dry run the label lists are the changes that WOULD have been made.
    """

    gmail_id: str
    status: TriageStatus
    source: DecisionSource = DecisionSource.NONE
    dry_run: bool
    decision: TriageDecision | None = None
    pending: PendingQuestion | None = None  # left for the user to answer
    guardrail_signals: list[GuardrailSignal] = []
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
        description="Only plan the changes. Forced for the keyword rules while "
        "EMAIL_TRIAGE_APPLY_KEYWORD_ACTIONS is false, and for the agent while "
        "EMAIL_TRIAGE_APPLY_AGENT_ACTIONS is false.",
    )
    reprocess: bool = Field(
        default=False, description="Also process emails already applied in Gmail."
    )


class TriageRunSummary(BaseModel):
    examined: int = 0  # message references read from Gmail
    # What `limit` counts, except the emails left for lack of the agent:
    # matched + no_match + failed + the agent's and the quarantined ones.
    processed: int = 0
    skipped: int = 0  # already applied, or gone from the label; not stored
    matched: int = 0  # by a keyword rule
    no_match: int = 0  # sent to review: no rule matched and the agent did not run
    failed: int = 0


class TriageAgentReport(BaseModel):
    """The agent path of one run (all zeros while the agent is disabled)."""

    enabled: bool = False
    dry_run: bool = True
    calls: int = 0
    classified: int = 0  # decided by the agent
    pending_decisions: int = 0  # questions left for the user
    quarantined: int = 0  # by the guardrail, without calling the agent
    over_limit: int = 0  # sent to review: no agent calls left in this run
    # Claude was not available: the agent was not called again in this run.
    unavailable: bool = False
    unavailable_cause: str | None = None
    # Emails left in INBOX for that reason, without result nor failed attempt.
    left_in_inbox: int = 0
    message: str | None = None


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
    guardrail_signals: list[GuardrailSignal]
    error: str | None


class TriageRunReport(BaseModel):
    batch_id: str
    requested_dry_run: bool
    dry_run: bool  # nothing was written in Gmail
    dry_run_forced: bool  # requested a real run, but the settings forbid it
    rules_dry_run: bool  # keyword rules and unmatched emails; see agent.dry_run
    summary: TriageRunSummary
    agent: TriageAgentReport = TriageAgentReport()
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


# --- Pending decisions (API) -------------------------------------------------------------


class DecisionStatus(StrEnum):
    PENDING = "pending"
    RESOLVED = "resolved"  # final, also when it was resolved in a dry run
    SUPERSEDED = "superseded"  # the email was triaged again: this one is out of date


class DecisionResolution(BaseModel):
    """The user's answer."""

    category: str | None = Field(
        default=None,
        max_length=LABEL_MAX_LENGTH,
        description="A category of triage or one of your Gmail labels. Required "
        "for keep and archive; an unknown one is an error, never a new label.",
    )
    action: TriageAction = Field(
        default=TriageAction.KEEP,
        description="keep and archive: the label and out of INBOX. trash: the "
        "pending-trash label, never Gmail's trash.",
    )
    mark_as_read: bool = False

    @field_validator("category")
    @classmethod
    def _strip_category(cls, category: str | None) -> str | None:
        return (category or "").strip() or None

    @model_validator(mode="after")
    def _has_a_label(self) -> Self:
        if self.category is None and self.action in (
            TriageAction.KEEP,
            TriageAction.ARCHIVE,
        ):
            raise ValueError("keep and archive need a category")
        return self


class DecisionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    created_at: datetime
    status: DecisionStatus
    reason: PendingReason
    question: str
    suggestions: list[Suggestion]
    confidence: float | None
    reasoning: str | None
    # What the agent proposed, if anything.
    category: str | None
    action: TriageAction | None

    gmail_id: str
    thread_id: str | None
    sender: str | None
    subject: str | None
    email_date: datetime | None
    result_id: int  # triage_results: where the question comes from
    run_id: str | None
    dry_run: bool  # the question comes from a dry run: Gmail was not touched

    resolved_at: datetime | None
    resolution_category: str | None
    resolution_action: TriageAction | None
    resolution_mark_as_read: bool | None
    resolution_dry_run: bool | None  # true: the answer was not applied in Gmail
    resolution_result_id: int | None


class DecisionPage(BaseModel):
    items: list[DecisionRead]
    total: int
    offset: int
    limit: int
