"""Keyword rules as the classifier sees them: immutable snapshots.

The rules live in PostgreSQL (keyword_rule_groups / keyword_rule_signals,
see models.py). Each triage run loads the active ones once
(KeywordRuleRepository.list_active_rules) and works on that snapshot.
"""

from collections.abc import Collection

from pydantic import BaseModel, ConfigDict, Field

from app.modules.email_processing.exceptions import InvalidKeywordGroup
from app.modules.email_processing.schemas import Signal, SignalStrength, SignalType


class KeywordRule(BaseModel):
    """Assign `label` when the signals match (see KeywordClassifier).

    If several rules match, the lowest `priority` number wins; ties go to the
    lowest id.
    """

    model_config = ConfigDict(frozen=True)

    id: int | None = None  # keyword_rule_groups.id; None for rules built in code
    label: str
    priority: int = 100
    signals: tuple[Signal, ...] = Field(min_length=1)


# Gmail system labels (ids and names): a group must not use them as its label.
RESERVED_GMAIL_LABELS = frozenset(
    {
        "INBOX",
        "SPAM",
        "TRASH",
        "UNREAD",
        "STARRED",
        "IMPORTANT",
        "SENT",
        "DRAFT",
        "CHAT",
    }
)
RESERVED_GMAIL_PREFIX = "CATEGORY_"


def check_group_state(*, is_active: bool, signals: Collection[Signal]) -> None:
    """Invariants of a group, checked before every write.

    An empty group may exist but is always inactive, and an active group must
    be able to match: weak senders alone never do, since they count as one
    weak signal however many there are.
    """
    if not is_active:
        return
    if not signals:
        raise InvalidKeywordGroup("a group without signals must be inactive")
    if not any(
        signal.strength == SignalStrength.STRONG or signal.type == SignalType.TEXT
        for signal in signals
    ):
        raise InvalidKeywordGroup(
            "an active group needs a strong signal or a text signal: "
            "weak senders alone can never match"
        )
