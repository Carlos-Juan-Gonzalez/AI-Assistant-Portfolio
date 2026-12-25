"""Fakes shared by the email triage and logging unit tests."""

import base64
import re
from collections import Counter
from collections.abc import (
    AsyncGenerator,
    AsyncIterator,
    Awaitable,
    Callable,
    Collection,
    Iterable,
    Sequence,
)
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any, cast

from app.integrations.gmail.client import GmailClient, GmailMessageRef, ReadOnlyGmail
from app.modules.email_processing.actions import (
    CategoryResolver,
    GmailLabels,
    GmailWriter,
    LabelPlanner,
)
from app.modules.email_processing.agent import EmailClassificationAgent
from app.modules.email_processing.classifiers.keyword import KeywordClassifier
from app.modules.email_processing.exceptions import TriageAlreadyRunning
from app.modules.email_processing.models import TriageResult
from app.modules.email_processing.repository import (
    APPLIED_STATUSES,
    KeywordRuleRepository,
    TriageResultRepository,
)
from app.modules.email_processing.rules.keyword_rules import KeywordRule
from app.modules.email_processing.run_lock import TriageRunLock
from app.modules.email_processing.schemas import (
    DecisionSource,
    Signal,
    SignalStrength,
    SignalType,
    TriageDecision,
    TriageStatus,
)
from app.modules.email_processing.service import EmailProcessingService
from app.modules.email_processing.triage import (
    DryRunApplier,
    EmailTriagePipeline,
    GmailPlanApplier,
    PlanApplier,
    TriageExecutor,
    TriagePlanner,
)
from app.modules.emails.schemas import EmailCreate, EmailPartCreate

TRASH = "Assistant/Trash"
REVIEW = "Assistant/Review"


def signal(value: str, strength: str = "strong", type: str = "text") -> Signal:
    return Signal(type=SignalType(type), strength=SignalStrength(strength), value=value)


def rule(
    label: str, *signals: str | Signal, id: int | None = None, priority: int = 100
) -> KeywordRule:
    """A rule; plain strings are strong text signals."""
    return KeywordRule(
        id=id,
        label=label,
        priority=priority,
        signals=tuple(signal(s) if isinstance(s, str) else s for s in signals),
    )


def b64url(text: str) -> str:
    """As Gmail sends it: base64url without padding."""
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def gmail_message(
    gmail_id: str, subject: str, body: str, labels: Iterable[str] = ("INBOX", "UNREAD")
) -> dict[str, Any]:
    return {
        "id": gmail_id,
        "threadId": "t-" + gmail_id,
        "labelIds": list(labels),
        "payload": {
            "mimeType": "text/plain",
            "headers": [
                {"name": "From", "value": "Tienda <hola@tienda.test>"},
                {"name": "Subject", "value": subject},
            ],
            "body": {"data": b64url(body)},
        },
    }


class FakeGmail:
    """In-memory mailbox: labels by id, messages, and the writes received."""

    def __init__(self, messages: dict[str, dict[str, Any]] | None = None) -> None:
        self.labels: list[dict[str, Any]] = [
            {"id": name, "name": name, "type": "system"}
            for name in ("INBOX", "UNREAD", "SPAM", "TRASH")
        ] + [{"id": "Label_1", "name": "Newsletters", "type": "user"}]
        # Insertion order = newest first, as Gmail lists them.
        self.messages = messages or {}
        self.modified: list[tuple[str, list[str], list[str]]] = []
        self.created: list[str] = []
        self.reads: list[str] = []

    def add(
        self,
        gmail_id: str,
        subject: str,
        body: str = "",
        received: datetime | None = None,
    ) -> None:
        message = gmail_message(gmail_id, subject, body)
        message["received"] = received or datetime.now(UTC)
        self.messages[gmail_id] = message

    def inbox(self) -> set[str]:
        return {id for id, m in self.messages.items() if "INBOX" in m["labelIds"]}

    def label_names(self, gmail_id: str) -> set[str]:
        return {self.name_of(id) for id in self.messages[gmail_id]["labelIds"]}

    # --- Reads ------------------------------------------------------------------------

    async def list_labels(self) -> list[dict[str, Any]]:
        return list(self.labels)

    async def iter_messages(
        self,
        *,
        query: str | None = None,
        label_ids: Iterable[str] = (),
        limit: int | None = None,
        page_size: int = 100,
    ) -> AsyncIterator[GmailMessageRef]:
        """Pages by position on the CURRENT mailbox, like Gmail: archiving
        while iterating skips messages. Understands `after:<epoch>`."""
        wanted = set(label_ids)
        after = re.fullmatch(r"after:(\d+)", query or "")

        def matching() -> list[dict[str, Any]]:
            return [
                m
                for m in self.messages.values()
                if wanted <= set(m["labelIds"])
                and (not after or m["received"].timestamp() >= int(after[1]))
            ][:limit]

        position = 0
        while page := matching()[position : position + page_size]:
            for message in page:
                self.reads.append(message["id"])
                yield GmailMessageRef.model_validate(message)
            position += page_size

    async def get_message(
        self, gmail_id: str, *, format: str = "full", metadata_headers: Any = ()
    ) -> dict[str, Any]:
        return self.messages[gmail_id]

    # --- Writes -----------------------------------------------------------------------

    async def create_label(self, name: str) -> dict[str, Any]:
        label = {"id": f"Label_{len(self.labels)}", "name": name, "type": "user"}
        self.labels.append(label)
        self.created.append(name)
        return label

    async def modify_labels(
        self, gmail_id: str, *, add: Any = (), remove: Any = ()
    ) -> dict[str, Any]:
        self.modified.append((gmail_id, list(add), list(remove)))
        if (message := self.messages.get(gmail_id)) is not None:
            kept = [id for id in message["labelIds"] if id not in set(remove)]
            message["labelIds"] = kept + list(add)
        return {}

    async def trash(self, gmail_id: str) -> dict[str, Any]:
        raise AssertionError("triage never uses Gmail's trash")

    def name_of(self, label_id: str) -> str:
        return next(label["name"] for label in self.labels if label["id"] == label_id)

    def last_change(self) -> tuple[set[str], set[str]]:
        _, add, remove = self.modified[-1]
        return {self.name_of(i) for i in add}, {self.name_of(i) for i in remove}


class WriteForbiddenGmail(FakeGmail):
    """Fails on ANY write: proves that dry runs and planning only read."""

    def __init__(self, messages: dict[str, dict[str, Any]] | None = None) -> None:
        super().__init__(messages)
        self.write_attempts: list[str] = []

    def _forbidden(self, method: str) -> AssertionError:
        self.write_attempts.append(method)
        return AssertionError(f"Gmail write attempted: {method}")

    async def create_label(self, name: str) -> dict[str, Any]:
        raise self._forbidden("create_label")

    async def modify_labels(
        self, gmail_id: str, *, add: Any = (), remove: Any = ()
    ) -> dict[str, Any]:
        raise self._forbidden("modify_labels")

    async def trash(self, gmail_id: str) -> dict[str, Any]:
        raise self._forbidden("trash")

    async def archive(self, gmail_id: str) -> dict[str, Any]:
        raise self._forbidden("archive")


class FakeAgent:
    def __init__(self, result: TriageDecision | Exception) -> None:
        self.result = result
        self.calls: list[str] = []

    async def classify(self, user_id: str, gmail_id: str) -> TriageDecision:
        self.calls.append(gmail_id)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


class FakeRuleRepository:
    """KeywordRuleRepository.list_active_rules over a mutable list of rules."""

    def __init__(self, rules: Iterable[KeywordRule]) -> None:
        self.rules = list(rules)
        self.loads = 0

    async def list_active_rules(self) -> tuple[KeywordRule, ...]:
        self.loads += 1
        return tuple(self.rules)


class FakeResultRepository:
    """TriageResultRepository in memory (only what TriageService uses)."""

    def __init__(self) -> None:
        self.rows: list[TriageResult] = []

    async def create(self, result: TriageResult) -> TriageResult:
        result.id = len(self.rows) + 1
        result.created_at = result.updated_at = datetime.now(UTC)
        self.rows.append(result)
        return result

    async def applied_gmail_ids(self, gmail_ids: Collection[str]) -> set[str]:
        return {
            row.gmail_id
            for row in self.rows
            if row.gmail_id in gmail_ids
            and not row.dry_run
            and row.status in {status.value for status in APPLIED_STATUSES}
        }

    async def settled_gmail_ids(
        self, gmail_ids: Collection[str], *, dry_run: bool
    ) -> set[str]:
        if not dry_run:
            return await self.applied_gmail_ids(gmail_ids)
        return {
            row.gmail_id
            for row in self.rows
            if row.gmail_id in gmail_ids
            and row.dry_run
            and row.status != TriageStatus.FAILED
        }

    async def failed_attempts(self, *, dry_run: bool) -> dict[str, int]:
        failed = Counter(
            row.gmail_id
            for row in self.rows
            if row.dry_run == dry_run and row.status == TriageStatus.FAILED
        )
        settled = await self.settled_gmail_ids(failed, dry_run=dry_run)
        return {id: count for id, count in failed.items() if id not in settled}


class FakeRunLock:
    """TriageRunLock in one process."""

    def __init__(self) -> None:
        self.held = False
        self.taken = 0

    @asynccontextmanager
    async def hold(self) -> AsyncGenerator[Callable[[], Awaitable[None]]]:
        if self.held:
            raise TriageAlreadyRunning
        self.held = True
        self.taken += 1

        async def ensure_held() -> None:
            assert self.held

        try:
            yield ensure_held
        finally:
            self.held = False


def as_run_lock(lock: FakeRunLock) -> TriageRunLock:
    return cast(TriageRunLock, lock)


def as_rule_repository(repo: FakeRuleRepository) -> KeywordRuleRepository:
    return cast(KeywordRuleRepository, repo)


def as_result_repository(repo: FakeResultRepository) -> TriageResultRepository:
    return cast(TriageResultRepository, repo)


def decision(**kwargs: Any) -> TriageDecision:
    defaults: dict[str, Any] = {"confidence": 0.95, "source": DecisionSource.AGENT}
    return TriageDecision(**(defaults | kwargs))


def email(
    gmail_id: str, subject: str, body: str, sender: str | None = None
) -> EmailCreate:
    return EmailCreate(
        gmail_id=gmail_id,
        thread_id="t",
        sender=sender,
        subject=subject,
        parts=[EmailPartCreate(mime_type="text/plain", data=b64url(body))],
    )


def triage_executor(
    gmail: FakeGmail,
    rules: Sequence[KeywordRule],
    *,
    dry_run: bool = False,
    min_confidence: float = 0.7,
) -> TriageExecutor:
    """Wired like build_triage_pipeline, on a fake mailbox."""
    labels = GmailLabels(ReadOnlyGmail(cast(GmailClient, gmail)))
    planner = TriagePlanner(
        categories=CategoryResolver(
            labels,
            rule_labels=lambda: [rule.label for rule in rules],
            internal_labels=[TRASH, REVIEW],
        ),
        labels=LabelPlanner(labels),
        trash_label=TRASH,
        review_label=REVIEW,
        min_confidence=min_confidence,
    )
    applier: PlanApplier = (
        DryRunApplier()
        if dry_run
        else GmailPlanApplier(GmailWriter(cast(GmailClient, gmail), labels))
    )
    return TriageExecutor(planner, applier)


def pipeline(
    agent: FakeAgent | None,
    gmail: FakeGmail,
    rules: Sequence[KeywordRule],
    *,
    dry_run: bool = False,
) -> EmailTriagePipeline:
    return EmailTriagePipeline(
        processing=EmailProcessingService([KeywordClassifier(rules)]),
        agent=cast(EmailClassificationAgent, agent) if agent else None,
        executor=triage_executor(gmail, rules, dry_run=dry_run),
    )
