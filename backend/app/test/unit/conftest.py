from typing import cast

import pytest

from app.integrations.gmail.client import GmailClient
from app.modules.email_processing.actions import GmailActions
from app.modules.email_processing.rules.keyword_rules import KeywordRule
from app.test.unit.fakes import REVIEW, TRASH, FakeGmail


@pytest.fixture
def rules() -> tuple[KeywordRule, ...]:
    """Snapshot of the active rules, as a triage run loads it."""
    return (KeywordRule(id=1, label="invoice", keywords=("factura",)),)


@pytest.fixture
def gmail() -> FakeGmail:
    return FakeGmail()


@pytest.fixture
def actions(gmail: FakeGmail, rules: tuple[KeywordRule, ...]) -> GmailActions:
    return GmailActions(
        cast(GmailClient, gmail),
        trash_label=TRASH,
        review_label=REVIEW,
        rule_labels=lambda: [rule.label for rule in rules],
    )
