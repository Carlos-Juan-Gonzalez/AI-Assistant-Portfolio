"""The mode of a triage run: what may write to Gmail and what is only planned.

Two switches, one per origin of the decision, resolved once per run:

- keyword rules (and unmatched emails sent to review):
  EMAIL_TRIAGE_APPLY_KEYWORD_ACTIONS
- the agent path (agent, quarantine, the user's answers):
  EMAIL_TRIAGE_APPLY_AGENT_ACTIONS

Nothing else checks the settings: build_triage_pipeline gives each origin its
own applier, and the Gmail writer is not built for the ones in dry run.
"""

from dataclasses import dataclass

from app.core.config import Settings
from app.modules.email_processing.schemas import DecisionSource

RULE_SOURCES = frozenset({DecisionSource.KEYWORD, DecisionSource.NONE})
AGENT_SOURCES = frozenset(
    {DecisionSource.AGENT, DecisionSource.GUARDRAIL, DecisionSource.USER}
)


@dataclass(frozen=True)
class RunMode:
    requested_dry_run: bool
    rules_dry_run: bool
    agent_dry_run: bool
    agent_enabled: bool = False

    @property
    def dry_run(self) -> bool:
        """Nothing in this run may write to Gmail."""
        return self.rules_dry_run and (self.agent_dry_run or not self.agent_enabled)

    @property
    def forced(self) -> bool:
        """A real run was requested but the settings do not allow any write."""
        return self.dry_run and not self.requested_dry_run

    @property
    def dry_sources(self) -> frozenset[DecisionSource]:
        """Origins whose dry results are still as far as an email can go.

        A dry result of any other origin is out of date: it can be applied now.
        """
        if self.dry_run:
            return RULE_SOURCES | AGENT_SOURCES
        if self.rules_dry_run:
            return RULE_SOURCES
        if self.agent_enabled and self.agent_dry_run:
            return AGENT_SOURCES
        return frozenset()


def resolve_run_mode(requested_dry_run: bool, config: Settings) -> RunMode:
    """The single place where a run's mode is decided.

    A setting at false forces the dry run of its origin whatever the request
    says; when true, the request decides.
    """
    return RunMode(
        requested_dry_run=requested_dry_run,
        rules_dry_run=requested_dry_run
        or not config.email_triage_apply_keyword_actions,
        agent_dry_run=requested_dry_run or not config.email_triage_apply_agent_actions,
        agent_enabled=config.email_triage_agent_enabled,
    )
