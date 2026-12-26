from collections import Counter
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime
from typing import Protocol

from app.core.logging import get_logger
from app.modules.email_processing.classifiers.base import Classifier
from app.modules.email_processing.exceptions import (
    InvalidKeywordGroup,
    KeywordGroupNotFound,
    KeywordProposalAlreadyResolved,
    KeywordProposalNotFound,
)
from app.modules.email_processing.models import KeywordRuleGroup
from app.modules.email_processing.normalization import extract_sender_address
from app.modules.email_processing.plain_text import EmailPartLike, extract_body_text
from app.modules.email_processing.repository import KeywordRuleRepository
from app.modules.email_processing.rules.keyword_rules import (
    RESERVED_GMAIL_LABELS,
    RESERVED_GMAIL_PREFIX,
    KeywordRule,
)
from app.modules.email_processing.rules.store import KeywordProposalStore
from app.modules.email_processing.schemas import (
    EmailContent,
    KeywordChangeProposal,
    KeywordChangeRequest,
    KeywordGroupCreate,
    KeywordGroupUpdate,
    ProcessingResult,
    ProposalStatus,
    Signal,
    SignalRef,
)

log = get_logger(__name__)


class EmailLike(Protocol):
    """Shape shared by the Email model and the EmailCreate/EmailRead schemas."""

    @property
    def gmail_id(self) -> str: ...

    @property
    def sender(self) -> str | None: ...  # raw From header

    @property
    def to(self) -> str | None: ...

    @property
    def cc(self) -> str | None: ...

    @property
    def subject(self) -> str | None: ...

    @property
    def date(self) -> datetime | None: ...

    @property
    def parts(self) -> Sequence[EmailPartLike]: ...


class EmailProcessingService:
    """Processes emails coming from the `emails` module: plain text + classification."""

    def __init__(self, classifiers: Sequence[Classifier]) -> None:
        # e.g. [KeywordClassifier(snapshot)]: the rules come from the database,
        # loaded once per triage run (KeywordRuleRepository.list_active_rules).
        self._classifiers = list(classifiers)

    def extract_content(self, email: EmailLike) -> EmailContent:
        return EmailContent(
            gmail_id=email.gmail_id,
            sender=extract_sender_address(email.sender),
            subject=(email.subject or "").strip(),
            body=extract_body_text(email.parts),
        )

    async def process(self, email: EmailLike) -> ProcessingResult:
        content = self.extract_content(email)
        classifications = [
            result
            for classifier in self._classifiers
            for result in await classifier.classify(content)
        ]
        return ProcessingResult(
            gmail_id=email.gmail_id, content=content, classifications=classifications
        )


def _signal_counts(signals: Iterable[SignalRef]) -> dict[str, int]:
    """For the logs: a sender signal may be somebody's address, never log values."""
    return dict(Counter(signal.type.value for signal in signals))


class KeywordRulesService:
    """Keyword rule groups (PostgreSQL) and the proposals to change them.

    The user manages the groups (API). Agents may only `propose`; nothing
    changes until the user calls `approve`. Proposals are kept in memory
    (KeywordProposalStore, provisional).

    Group invariants (empty groups are always inactive, an active group must
    be able to match) are checked by the repository on the state
    it commits.
    """

    def __init__(
        self,
        rules: KeywordRuleRepository,
        proposals: KeywordProposalStore,
        *,
        internal_labels: Sequence[str] = (),
    ) -> None:
        self._rules = rules
        self._proposals = proposals
        # Triage's own labels (pending trash, review): never a rule label.
        self._internal = {label.casefold() for label in internal_labels}

    # --- Groups ----------------------------------------------------------------------

    async def list_rules(self) -> tuple[KeywordRule, ...]:
        """The active rules, as the classifier uses them."""
        return await self._rules.list_active_rules()

    async def list_groups(
        self, *, active: bool | None = None
    ) -> Sequence[KeywordRuleGroup]:
        return await self._rules.list_groups(active=active)

    async def get_group(self, group_id: int) -> KeywordRuleGroup:
        group = await self._rules.get(group_id)
        if group is None:
            raise KeywordGroupNotFound(group_id)
        return group

    async def create_group(self, data: KeywordGroupCreate) -> KeywordRuleGroup:
        self._check_label(data.label)
        group = await self._rules.create_group(
            label=data.label,
            priority=data.priority,
            is_active=data.is_active,
            signals=data.signals,
        )
        log.info(
            "keyword_rules.group.created",
            group_id=group.id,
            label=group.label,
            priority=group.priority,
            is_active=group.is_active,
            signals=_signal_counts(data.signals),
        )
        return group

    async def update_group(
        self, group_id: int, data: KeywordGroupUpdate
    ) -> KeywordRuleGroup:
        values = data.model_dump(exclude_unset=True, exclude_none=True)
        if "label" in values:
            self._check_label(values["label"])
        group = await self._rules.update_group(group_id, values)
        if group is None:
            raise KeywordGroupNotFound(group_id)
        log.info(
            "keyword_rules.group.updated",
            group_id=group_id,
            label=group.label,
            changed=sorted(values),
            is_active=group.is_active,
        )
        return group

    async def delete_group(self, group_id: int) -> None:
        if not await self._rules.delete(group_id):
            raise KeywordGroupNotFound(group_id)
        log.info("keyword_rules.group.deleted", group_id=group_id)

    async def add_signals(
        self, group_id: int, signals: Sequence[Signal]
    ) -> KeywordRuleGroup:
        group = await self._rules.add_signals(group_id, signals)
        if group is None:
            raise KeywordGroupNotFound(group_id)
        log.info(
            "keyword_rules.signals.added",
            group_id=group_id,
            label=group.label,
            signals=_signal_counts(signals),
        )
        return group

    async def remove_signal(self, group_id: int, signal_id: int) -> KeywordRuleGroup:
        """Removing the last signal leaves the group empty and inactive."""
        group = await self._rules.remove_signal(group_id, signal_id)
        if group is None:
            raise KeywordGroupNotFound(group_id)
        log.info(
            "keyword_rules.signals.removed",
            group_id=group_id,
            label=group.label,
            signal_id=signal_id,
            remaining=len(group.signals),
            is_active=group.is_active,
        )
        return group

    def _check_label(self, label: str) -> None:
        upper = label.upper()
        if upper in RESERVED_GMAIL_LABELS or upper.startswith(RESERVED_GMAIL_PREFIX):
            raise InvalidKeywordGroup(f"{label!r} is a Gmail system label")
        if label.casefold() in self._internal:
            raise InvalidKeywordGroup(f"{label!r} is reserved for email triage")

    # --- Proposals (agents) -------------------------------------------------------------

    def propose(
        self, change: KeywordChangeRequest, *, proposed_by: str
    ) -> KeywordChangeProposal:
        proposal = KeywordChangeProposal(**change.model_dump(), proposed_by=proposed_by)
        self._proposals.save(proposal)
        return proposal

    def list_proposals(
        self, status: ProposalStatus | None = ProposalStatus.PENDING
    ) -> list[KeywordChangeProposal]:
        return self._proposals.list(status)

    def get_proposal(self, proposal_id: str) -> KeywordChangeProposal:
        proposal = self._proposals.get(proposal_id)
        if proposal is None:
            raise KeywordProposalNotFound(proposal_id)
        return proposal

    async def preview(self, proposal: KeywordChangeRequest) -> list[Signal]:
        """Signals the group would have if approved now (empty: group left inactive)."""
        group = await self._rules.get_by_label(proposal.label)
        current = [row.to_signal() for row in group.signals] if group else []
        removed = {ref.key for ref in proposal.remove}
        signals = {s.key: s for s in current if s.key not in removed}
        for signal in proposal.add:
            existing = signals.get(signal.key, signal)
            signals[signal.key] = existing.model_copy(
                update={"strength": signal.strength}
            )
        return list(signals.values())

    async def approve(self, proposal_id: str) -> KeywordRuleGroup | None:
        """Apply the proposal to the groups in the database.

        Returns the group (inactive if left empty), or None when the proposal
        only removed signals from a label that has no group.
        """
        proposal = self._pending(proposal_id)
        self._check_label(proposal.label)
        group = await self._rules.apply_signal_change(
            proposal.label, add=proposal.add, remove=proposal.remove
        )
        self._resolve(proposal, ProposalStatus.APPROVED)
        if group is not None:
            log.info(
                "keyword_rules.proposal.approved",
                proposal_id=proposal.id,
                group_id=group.id,
                label=group.label,
                added=_signal_counts(proposal.add),
                removed=_signal_counts(proposal.remove),
                is_active=group.is_active,
            )
        return group

    def reject(self, proposal_id: str) -> KeywordChangeProposal:
        return self._resolve(self._pending(proposal_id), ProposalStatus.REJECTED)

    def _pending(self, proposal_id: str) -> KeywordChangeProposal:
        proposal = self.get_proposal(proposal_id)
        if proposal.status != ProposalStatus.PENDING:
            raise KeywordProposalAlreadyResolved(proposal_id, proposal.status)
        return proposal

    def _resolve(
        self, proposal: KeywordChangeProposal, status: ProposalStatus
    ) -> KeywordChangeProposal:
        resolved = proposal.model_copy(
            update={"status": status, "resolved_at": datetime.now(UTC)}
        )
        self._proposals.save(resolved)
        return resolved
