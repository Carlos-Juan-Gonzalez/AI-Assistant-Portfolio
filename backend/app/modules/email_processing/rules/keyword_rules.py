"""Keyword rules as the classifier sees them: immutable snapshots.

The rules live in PostgreSQL (keyword_rule_groups / keyword_rule_keywords,
see models.py). Each triage run loads the active ones once
(KeywordRuleRepository.list_active_rules) and works on that snapshot.
"""

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.modules.email_processing.exceptions import InvalidKeywordGroup
from app.modules.email_processing.schemas import EmailField


class KeywordRule(BaseModel):
    """Assign `label` when at least `min_matches` distinct keywords appear in `fields`.

    Matching ignores case and accents and works on whole words ("pago" does not
    match "pagoda"). A keyword may be several words ("código de verificación").
    """

    model_config = ConfigDict(frozen=True)

    id: int | None = None  # keyword_rule_groups.id; None for rules built in code
    label: str
    keywords: tuple[str, ...] = Field(min_length=1)
    fields: tuple[EmailField, ...] = (EmailField.SUBJECT, EmailField.BODY)
    min_matches: int = Field(default=1, ge=1)

    @field_validator("keywords")
    @classmethod
    def _strip_keywords(cls, keywords: tuple[str, ...]) -> tuple[str, ...]:
        cleaned = tuple(kw.strip() for kw in keywords if kw.strip())
        if not cleaned:
            raise ValueError("at least one non-empty keyword is required")
        return cleaned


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


def check_group_state(*, is_active: bool, keyword_count: int, min_matches: int) -> None:
    """Invariants of a group, checked before every write.

    An empty group may exist but is always inactive, and an active group must
    be able to match: at least `min_matches` keywords.
    """
    if not is_active:
        return
    if keyword_count == 0:
        raise InvalidKeywordGroup("a group without keywords must be inactive")
    if keyword_count < min_matches:
        raise InvalidKeywordGroup(
            f"an active group needs at least min_matches ({min_matches}) keywords; "
            f"it would have {keyword_count}. Lower min_matches or deactivate it first"
        )
