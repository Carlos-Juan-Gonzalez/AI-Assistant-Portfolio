from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Protocol

from app.modules.email_processing.classifiers.base import Classifier
from app.modules.email_processing.classifiers.keyword import (
    KeywordClassifier,
    normalize,
)
from app.modules.email_processing.exceptions import (
    KeywordProposalAlreadyResolved,
    KeywordProposalNotFound,
)
from app.modules.email_processing.plain_text import EmailPartLike, extract_body_text
from app.modules.email_processing.rules.keyword_rules import (
    DEFAULT_KEYWORD_RULES,
    KeywordRule,
)
from app.modules.email_processing.rules.store import (
    KeywordProposalStore,
    KeywordRuleStore,
)
from app.modules.email_processing.schemas import (
    EmailContent,
    KeywordChangeProposal,
    KeywordChangeRequest,
    ProcessingResult,
    ProposalStatus,
)


class EmailLike(Protocol):
    """Shape shared by the Email model and the EmailCreate/EmailRead schemas."""

    @property
    def gmail_id(self) -> str: ...

    @property
    def subject(self) -> str | None: ...

    @property
    def parts(self) -> Sequence[EmailPartLike]: ...


def default_classifiers(rule_store: KeywordRuleStore | None = None) -> list[Classifier]:
    """Pass the same `rule_store` as KeywordRulesService so approved changes apply."""
    return [KeywordClassifier(rule_store or KeywordRuleStore(DEFAULT_KEYWORD_RULES))]


class EmailProcessingService:
    """Processes emails coming from the `emails` module: plain text + classification."""

    def __init__(self, classifiers: Sequence[Classifier] | None = None) -> None:
        self._classifiers = (
            list(classifiers) if classifiers is not None else default_classifiers()
        )

    def extract_content(self, email: EmailLike) -> EmailContent:
        return EmailContent(
            gmail_id=email.gmail_id,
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


class KeywordRulesService:
    """Keyword rules and the proposals to change them.

    Agents may only `propose`; nothing changes until the user calls `approve`.
    """

    def __init__(
        self, rules: KeywordRuleStore, proposals: KeywordProposalStore
    ) -> None:
        self._rules = rules
        self._proposals = proposals

    def list_rules(self) -> list[KeywordRule]:
        return self._rules.list()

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

    def preview(self, proposal: KeywordChangeRequest) -> list[str]:
        """Keywords the rule would have if approved now (empty: the rule is removed)."""
        current = self._rules.get(proposal.label)
        keywords = list(current.keywords) if current else []
        removed = {normalize(kw) for kw in proposal.remove}
        keywords = [kw for kw in keywords if normalize(kw) not in removed]
        seen = {normalize(kw) for kw in keywords}
        for kw in proposal.add:
            if normalize(kw) not in seen:
                keywords.append(kw)
                seen.add(normalize(kw))
        return keywords

    def approve(self, proposal_id: str) -> KeywordRule | None:
        """Apply the proposal to the current rules. Returns the rule, or None if removed."""
        proposal = self._pending(proposal_id)
        keywords = self.preview(proposal)
        current = self._rules.get(proposal.label)

        rule: KeywordRule | None = None
        if keywords:
            rule = (
                current.model_copy(update={"keywords": keywords})
                if current
                else KeywordRule(label=proposal.label, keywords=keywords)
            )
            self._rules.save(rule)
        else:
            self._rules.delete(proposal.label)

        self._resolve(proposal, ProposalStatus.APPROVED)
        return rule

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
