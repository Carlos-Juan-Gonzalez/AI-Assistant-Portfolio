"""Gmail changes that email triage can make: planned first, written separately.

Every action is expressed as a LabelChange (label names to add/remove), so
several actions on one email are merged and sent in a single `modify` call:

    label "invoice" + mark as read + archive
      -> add ["invoice"], remove ["UNREAD", "INBOX"]

Planning and writing are different components:

- GmailLabels, CategoryResolver and LabelPlanner only READ Gmail (labels).
  A LabelPlan says what would change, including the user labels that would
  have to be created.
- GmailWriter is the only component that modifies Gmail: it creates the
  missing labels and sends the `modify` call. Dry-run triage never builds it.

"Trash" never calls Gmail's trash endpoint: it applies the pending-trash label
(and archives), so the user can review it from the frontend and decide.
"""

import asyncio
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, Protocol

from app.core.logging import get_logger
from app.integrations.gmail.exceptions import GmailApiError
from app.modules.email_processing.exceptions import LabelUnavailable

log = get_logger(__name__)

INBOX = "INBOX"
UNREAD = "UNREAD"
SPAM = "SPAM"


class LabelReader(Protocol):
    async def list_labels(self) -> list[dict[str, Any]]: ...


class LabelWriter(LabelReader, Protocol):
    async def create_label(self, name: str) -> dict[str, Any]: ...

    async def modify_labels(
        self, message_id: str, *, add: Iterable[str] = (), remove: Iterable[str] = ()
    ) -> dict[str, Any]: ...


@dataclass(frozen=True)
class LabelChange:
    """Label names (user labels) or ids (system labels: INBOX, UNREAD, SPAM...)."""

    add: frozenset[str] = field(default_factory=frozenset)
    remove: frozenset[str] = field(default_factory=frozenset)

    @classmethod
    def merge(cls, changes: Iterable["LabelChange"]) -> "LabelChange":
        add: set[str] = set()
        remove: set[str] = set()
        for change in changes:
            add |= change.add
            remove |= change.remove
        # Adding wins: never send the same label in both lists.
        return cls(frozenset(add), frozenset(remove - add))

    def __bool__(self) -> bool:
        return bool(self.add or self.remove)


MARK_AS_READ = LabelChange(remove=frozenset({UNREAD}))
ARCHIVE = LabelChange(remove=frozenset({INBOX}))
MOVE_TO_SPAM = LabelChange(add=frozenset({SPAM}), remove=frozenset({INBOX}))


def add_label(name: str) -> LabelChange:
    return LabelChange(add=frozenset({name}))


def remove_label(name: str) -> LabelChange:
    return LabelChange(remove=frozenset({name}))


def pending_trash(trash_label: str) -> LabelChange:
    return LabelChange(add=frozenset({trash_label}), remove=frozenset({INBOX}))


# --- Reading (planning) --------------------------------------------------------------------

LabelCreator = Callable[[str], Awaitable[dict[str, Any] | None]]


class GmailLabels:
    """Name -> label lookup of the mailbox labels, cached. Never writes to Gmail.

    `id_for(..., create=...)` lets a writer add a missing label under the same
    lock (one creation even if several emails need it at once); the creator
    comes from GmailWriter, this class has no way to create anything itself.
    """

    def __init__(self, gmail: LabelReader) -> None:
        self._gmail = gmail
        self._by_name: dict[str, dict[str, Any]] | None = None
        self._lock = asyncio.Lock()

    async def _load(self, *, refresh: bool = False) -> dict[str, dict[str, Any]]:
        if self._by_name is None or refresh:
            labels = await self._gmail.list_labels()
            # Gmail label names are unique ignoring case.
            self._by_name = {label["name"].casefold(): label for label in labels}
        return self._by_name

    async def user_label_names(self) -> list[str]:
        async with self._lock:
            labels = await self._load()
        return sorted(
            (label["name"] for label in labels.values() if label.get("type") == "user"),
            key=str.casefold,
        )

    async def id_for(
        self, name: str, *, create: LabelCreator | None = None
    ) -> str | None:
        async with self._lock:
            labels = await self._load()
            label = labels.get(name.casefold())
            if label is None and create is not None:
                label = await create(name)
                if label is None:  # created meanwhile elsewhere: reload
                    label = (await self._load(refresh=True)).get(name.casefold())
                else:
                    labels[name.casefold()] = label
        return label["id"] if label else None


class CategoryResolver:
    """Categories an email can get: the given ones (rule labels, extra
    categories) and, with `user_labels`, the user's own Gmail labels too."""

    def __init__(
        self,
        labels: GmailLabels,
        *,
        rule_labels: Callable[[], Iterable[str]],
        internal_labels: Iterable[str],
        user_labels: bool = True,
    ) -> None:
        self._labels = labels
        self._user_labels = user_labels
        self._rule_labels = rule_labels
        self._internal = {name.casefold() for name in internal_labels}

    async def available(self) -> list[str]:
        """Rule labels first (their spelling wins), internal labels excluded."""
        seen: dict[str, str] = {}
        own = await self._labels.user_label_names() if self._user_labels else []
        for name in [*self._rule_labels(), *own]:
            if name.casefold() not in self._internal:
                seen.setdefault(name.casefold(), name)
        return sorted(seen.values(), key=str.casefold)

    async def resolve(self, category: str | None) -> str | None:
        """Canonical spelling of an available category; None if missing or unknown."""
        if not category:
            return None
        wanted = category.strip().casefold()
        return next(
            (name for name in await self.available() if name.casefold() == wanted),
            None,
        )


@dataclass(frozen=True)
class LabelPlan:
    """Merged change for one email and the user labels it would need to create."""

    change: LabelChange
    to_create: frozenset[str] = frozenset()


class LabelPlanner:
    def __init__(self, labels: GmailLabels) -> None:
        self._labels = labels

    async def plan(self, *changes: LabelChange) -> LabelPlan:
        change = LabelChange.merge(changes)
        to_create = frozenset(
            [name for name in change.add if await self._labels.id_for(name) is None]
        )
        return LabelPlan(change, to_create)


# --- Writing --------------------------------------------------------------------------------


class GmailWriter:
    """The only component that modifies Gmail (label creation and `modify`)."""

    def __init__(self, gmail: LabelWriter, labels: GmailLabels) -> None:
        self._gmail = gmail
        self._labels = labels

    async def ensure_label(self, name: str) -> str | None:
        return await self._labels.id_for(name, create=self._create)

    async def _create(self, name: str) -> dict[str, Any] | None:
        try:
            label = await self._gmail.create_label(name)
        except GmailApiError as exc:
            if exc.status_code != 409:
                raise
            return None  # created meanwhile (another process, a lost response)
        log.info("gmail.label.created", label=name, label_id=label["id"])
        return label

    async def apply(self, gmail_id: str, plan: LabelPlan) -> LabelChange:
        """Apply the planned change in one call; missing user labels are created.

        If a label is not available nothing is sent: an email must never leave
        the inbox without its label.
        """
        change = plan.change
        if not change:
            return change
        add: list[str] = []
        for name in sorted(change.add):
            label_id = await self.ensure_label(name)
            if label_id is None:
                raise LabelUnavailable(name)
            add.append(label_id)
        # A label that does not exist cannot be on the message: nothing to remove.
        remove = [
            label_id
            for name in sorted(change.remove)
            if (label_id := await self._labels.id_for(name)) is not None
        ]
        await self._gmail.modify_labels(gmail_id, add=add, remove=remove)
        return change


class GmailActions:
    """Immediate triage actions on Gmail (plan + write), for agents acting directly.

    Writes to Gmail: never used by dry-run triage. Callers validate categories
    before labelling.
    """

    def __init__(
        self,
        gmail: LabelWriter,
        *,
        trash_label: str,
        review_label: str,
        rule_labels: Callable[[], Iterable[str]] = lambda: (),
        labels: GmailLabels | None = None,
    ) -> None:
        labels = labels or GmailLabels(gmail)
        self.trash_label = trash_label
        self.review_label = review_label
        self._categories = CategoryResolver(
            labels, rule_labels=rule_labels, internal_labels=[trash_label, review_label]
        )
        self._planner = LabelPlanner(labels)
        self._writer = GmailWriter(gmail, labels)

    # --- Categories -------------------------------------------------------------------

    async def available_categories(self) -> list[str]:
        """Keyword rule labels + the user's own Gmail labels (not the internal ones)."""
        return await self._categories.available()

    async def resolve_category(self, category: str | None) -> str | None:
        """Canonical spelling of an available category; None if missing or unknown."""
        return await self._categories.resolve(category)

    # --- Changes ----------------------------------------------------------------------

    @staticmethod
    def label(name: str) -> LabelChange:
        return add_label(name)

    def trash(self) -> LabelChange:
        return pending_trash(self.trash_label)

    def review(self) -> LabelChange:
        return add_label(self.review_label)

    async def apply(self, gmail_id: str, *changes: LabelChange) -> LabelChange:
        """Apply the merged changes in one call; missing user labels are created."""
        return await self._writer.apply(gmail_id, await self._planner.plan(*changes))

    # --- One action at a time (agent tools) -----------------------------------------------

    async def apply_label(self, gmail_id: str, name: str) -> LabelChange:
        return await self.apply(gmail_id, self.label(name))

    async def mark_as_read(self, gmail_id: str) -> LabelChange:
        return await self.apply(gmail_id, MARK_AS_READ)

    async def archive(self, gmail_id: str) -> LabelChange:
        return await self.apply(gmail_id, ARCHIVE)

    async def move_to_spam(self, gmail_id: str) -> LabelChange:
        return await self.apply(gmail_id, MOVE_TO_SPAM)

    async def move_to_trash(self, gmail_id: str) -> LabelChange:
        """Pending-trash label, not Gmail's trash: the user approves the deletion."""
        return await self.apply(gmail_id, self.trash())
