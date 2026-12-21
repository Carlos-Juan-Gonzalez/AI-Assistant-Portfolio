"""In-memory storage for keyword change proposals.

PROVISIONAL: proposals are lost on restart and are not shared between
processes (API / worker). They stay here until the agent's proposal flow is
picked up again; the rules themselves live in PostgreSQL
(KeywordRuleRepository). The service only uses the methods below.
"""

from app.modules.email_processing.schemas import KeywordChangeProposal, ProposalStatus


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
