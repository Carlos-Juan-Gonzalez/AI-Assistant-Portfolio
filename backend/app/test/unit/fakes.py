"""Fakes shared by the email triage and logging unit tests."""

import base64
from typing import Any, cast

from app.modules.email_processing.actions import GmailActions
from app.modules.email_processing.agent import EmailClassificationAgent
from app.modules.email_processing.classifiers.keyword import KeywordClassifier
from app.modules.email_processing.rules.store import KeywordRuleStore
from app.modules.email_processing.schemas import DecisionSource, TriageDecision
from app.modules.email_processing.service import EmailProcessingService
from app.modules.email_processing.triage import EmailTriagePipeline, TriageExecutor
from app.modules.emails.schemas import EmailCreate, EmailPartCreate

TRASH = "Assistant/Trash"
REVIEW = "Assistant/Review"


def b64url(text: str) -> str:
    """As Gmail sends it: base64url without padding."""
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


class FakeGmail:
    """In-memory mailbox: labels by id and the modify calls received."""

    def __init__(self, messages: dict[str, dict[str, Any]] | None = None) -> None:
        self.labels: list[dict[str, Any]] = [
            {"id": name, "name": name, "type": "system"}
            for name in ("INBOX", "UNREAD", "SPAM", "TRASH")
        ] + [{"id": "Label_1", "name": "Newsletters", "type": "user"}]
        self.messages = messages or {}
        self.modified: list[tuple[str, list[str], list[str]]] = []
        self.created: list[str] = []

    async def list_labels(self) -> list[dict[str, Any]]:
        return list(self.labels)

    async def create_label(self, name: str) -> dict[str, Any]:
        label = {"id": f"Label_{len(self.labels)}", "name": name, "type": "user"}
        self.labels.append(label)
        self.created.append(name)
        return label

    async def modify_labels(
        self, gmail_id: str, *, add: Any = (), remove: Any = ()
    ) -> dict[str, Any]:
        self.modified.append((gmail_id, list(add), list(remove)))
        return {}

    async def get_message(
        self, gmail_id: str, *, format: str = "full"
    ) -> dict[str, Any]:
        return self.messages[gmail_id]

    def name_of(self, label_id: str) -> str:
        return next(label["name"] for label in self.labels if label["id"] == label_id)

    def last_change(self) -> tuple[set[str], set[str]]:
        _, add, remove = self.modified[-1]
        return {self.name_of(i) for i in add}, {self.name_of(i) for i in remove}


class FakeAgent:
    def __init__(self, result: TriageDecision | Exception) -> None:
        self.result = result
        self.calls: list[str] = []

    async def classify(self, user_id: str, gmail_id: str) -> TriageDecision:
        self.calls.append(gmail_id)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def decision(**kwargs: Any) -> TriageDecision:
    defaults: dict[str, Any] = {"confidence": 0.95, "source": DecisionSource.AGENT}
    return TriageDecision(**(defaults | kwargs))


def email(gmail_id: str, subject: str, body: str) -> EmailCreate:
    return EmailCreate(
        gmail_id=gmail_id,
        thread_id="t",
        subject=subject,
        parts=[EmailPartCreate(mime_type="text/plain", data=b64url(body))],
    )


def pipeline(
    agent: FakeAgent, actions: GmailActions, rule_store: KeywordRuleStore
) -> EmailTriagePipeline:
    return EmailTriagePipeline(
        processing=EmailProcessingService([KeywordClassifier(rule_store)]),
        agent=cast(EmailClassificationAgent, agent),
        executor=TriageExecutor(actions, min_confidence=0.7),
    )
