"""In-memory storage for keyword rules and change proposals.

PROVISIONAL: everything is lost on restart and is not shared between processes
(API / worker). Swap these classes for DB repositories when the frontend exists;
the service only uses the methods below.
"""

from collections.abc import Iterable

from app.modules.email_processing.rules.keyword_rules import KeywordRule
from app.modules.email_processing.schemas import KeywordChangeProposal, ProposalStatus


class KeywordRuleStore:
    def __init__(self, rules: Iterable[KeywordRule] = ()) -> None:
        self._rules = {rule.label: rule for rule in rules}
        # Bumped on every write so classifiers know when to recompile.
        self.version = 0

    def list(self) -> list[KeywordRule]:
        return list(self._rules.values())

    def get(self, label: str) -> KeywordRule | None:
        return self._rules.get(label)

    def save(self, rule: KeywordRule) -> None:
        self._rules[rule.label] = rule
        self.version += 1

    def delete(self, label: str) -> None:
        if self._rules.pop(label, None) is not None:
            self.version += 1


class KeywordProposalStore:
    def __init__(self) -> None:
        self._proposals: dict[str, KeywordChangeProposal] = {}

    def save(self, proposal: KeywordChangeProposal) -> None:
        self._proposals[proposal.id] = proposal

    def get(self, proposal_id: str) -> KeywordChangeProposal | None:
        return self._proposals.get(proposal_id)

    def list(self, status: ProposalStatus | None = None) -> list[KeywordChangeProposal]:
        return [
            p for p in self._proposals.values() if status is None or p.status == status
        ]
