"""Gmail changes that email triage can make.

Every action is expressed as a LabelChange (label names to add/remove), so
several actions on one email are merged and sent in a single `modify` call:

    label "invoice" + mark as read + archive
      -> add ["invoice"], remove ["UNREAD", "INBOX"]

"Trash" never calls Gmail's trash endpoint: it applies the pending-trash label
(and archives), so the user can review it from the frontend and decide.
"""

import asyncio
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from app.core.logging import get_logger
from app.integrations.gmail.client import GmailClient
from app.integrations.gmail.exceptions import GmailApiError

log = get_logger(__name__)

INBOX = "INBOX"
UNREAD = "UNREAD"
SPAM = "SPAM"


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


class GmailLabels:
    """Name -> id lookup of the mailbox labels, cached, creating user labels on demand."""

    def __init__(self, gmail: GmailClient) -> None:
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

    async def id_for(self, name: str, *, create: bool = False) -> str | None:
        async with self._lock:  # one creation even if several emails need it at once
            labels = await self._load()
            label = labels.get(name.casefold())
            if label is None and create:
                label = await self._create(name)
        return label["id"] if label else None

    async def _create(self, name: str) -> dict[str, Any] | None:
        try:
            label = await self._gmail.create_label(name)
        except GmailApiError as exc:
            if exc.status_code != 409:
                raise
            # Created meanwhile (another process, or a lost response): reload.
            return (await self._load(refresh=True)).get(name.casefold())
        log.info("gmail.label.created", label=name, label_id=label["id"])
        assert self._by_name is not None
        self._by_name[name.casefold()] = label
        return label


class GmailActions:
    """Triage actions on Gmail. Callers validate categories before labelling."""

    def __init__(
        self,
        gmail: GmailClient,
        *,
        trash_label: str,
        review_label: str,
        rule_labels: Callable[[], Iterable[str]] = lambda: (),
        labels: GmailLabels | None = None,
    ) -> None:
        self._gmail = gmail
        self._labels = labels or GmailLabels(gmail)
        self.trash_label = trash_label
        self.review_label = review_label
        self._rule_labels = rule_labels

    # --- Categories -------------------------------------------------------------------

    async def available_categories(self) -> list[str]:
        """Keyword rule labels + the user's own Gmail labels (not the internal ones)."""
        internal = {self.trash_label.casefold(), self.review_label.casefold()}
        seen: dict[str, str] = {}
        for name in [*self._rule_labels(), *await self._labels.user_label_names()]:
            if name.casefold() not in internal:
                seen.setdefault(name.casefold(), name)
        return sorted(seen.values(), key=str.casefold)

    async def resolve_category(self, category: str | None) -> str | None:
        """Canonical spelling of an available category; None if missing or unknown."""
        if not category:
            return None
        wanted = category.strip().casefold()
        return next(
            (
                name
                for name in await self.available_categories()
                if name.casefold() == wanted
            ),
            None,
        )

    # --- Changes ----------------------------------------------------------------------

    @staticmethod
    def label(name: str) -> LabelChange:
        return LabelChange(add=frozenset({name}))

    def trash(self) -> LabelChange:
        return LabelChange(add=frozenset({self.trash_label}), remove=frozenset({INBOX}))

    def review(self) -> LabelChange:
        return LabelChange(add=frozenset({self.review_label}))

    async def apply(self, gmail_id: str, *changes: LabelChange) -> LabelChange:
        """Apply the merged changes in one call; missing user labels are created."""
        change = LabelChange.merge(changes)
        if not change:
            return change
        add = [
            label_id
            for name in sorted(change.add)
            if (label_id := await self._labels.id_for(name, create=True)) is not None
        ]
        # A label that does not exist cannot be on the message: nothing to remove.
        remove = [
            label_id
            for name in sorted(change.remove)
            if (label_id := await self._labels.id_for(name)) is not None
        ]
        await self._gmail.modify_labels(gmail_id, add=add, remove=remove)
        return change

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
