from typing import Any, cast

import pytest
from claude_agent_sdk import ResultMessage

from app.integrations.claude_agent.exceptions import (
    ClaudeAgentUnavailable,
    UnavailableCause,
)
from app.integrations.gmail.client import GmailClient
from app.integrations.gmail.exceptions import GmailApiError
from app.modules.email_processing.actions import GmailActions, LabelChange
from app.modules.email_processing.agent import _parse
from app.modules.email_processing.classifiers.keyword import KeywordClassifier
from app.modules.email_processing.exceptions import AgentClassificationError
from app.modules.email_processing.rules.keyword_rules import KeywordRule
from app.modules.email_processing.schemas import (
    DecisionSource,
    TriageAction,
    TriageStatus,
)
from app.modules.email_processing.service import EmailProcessingService
from app.modules.email_processing.triage_tools import build_triage_tools
from app.test.unit.fakes import (
    REVIEW,
    TRASH,
    FakeAgent,
    FakeGmail,
    decision,
    email,
    gmail_message,
    pipeline,
    result_message,
    triage_executor,
)

Rules = tuple[KeywordRule, ...]


# --- GmailActions ---------------------------------------------------------------------


def test_label_changes_merge_and_add_wins() -> None:
    merged = LabelChange.merge(
        [
            LabelChange(add=frozenset({"A"})),
            LabelChange(remove=frozenset({"A", "INBOX"})),
        ]
    )
    assert merged == LabelChange(add=frozenset({"A"}), remove=frozenset({"INBOX"}))


async def test_available_categories_merge_rules_and_user_labels(
    gmail: FakeGmail, actions: GmailActions
) -> None:
    await gmail.create_label(TRASH)  # internal labels are never categories
    assert await actions.available_categories() == ["invoice", "Newsletters"]
    assert await actions.resolve_category("newsletters") == "Newsletters"
    assert await actions.resolve_category("unknown") is None


async def test_move_to_trash_uses_pending_label_not_gmail_trash(
    gmail: FakeGmail, actions: GmailActions
) -> None:
    await actions.move_to_trash("m1")
    assert gmail.created == [TRASH]
    assert gmail.last_change() == ({TRASH}, {"INBOX"})
    await actions.move_to_trash("m2")
    assert gmail.created == [TRASH]  # created once, then reused


# --- TriageExecutor ------------------------------------------------------------------


async def test_executor_applies_everything_in_one_call(
    gmail: FakeGmail, rules: Rules
) -> None:
    executor = triage_executor(gmail, rules)
    outcome = await executor.execute(
        "m1",
        decision(
            category="newsletters", action=TriageAction.ARCHIVE, mark_as_read=True
        ),
    )
    assert len(gmail.modified) == 1
    assert gmail.last_change() == ({"Newsletters"}, {"INBOX", "UNREAD"})
    assert not outcome.needs_review
    assert outcome.added_labels == ["Newsletters"]


async def test_executor_spam_without_category(gmail: FakeGmail, rules: Rules) -> None:
    executor = triage_executor(gmail, rules)
    spam = decision(
        category=None, action=TriageAction.SPAM, source=DecisionSource.KEYWORD
    )
    await executor.execute("m1", spam)
    assert gmail.last_change() == ({"SPAM"}, {"INBOX"})


@pytest.mark.parametrize(
    "bad",
    [
        {"category": "invoice", "action": TriageAction.TRASH, "confidence": 0.5},
        {"category": "made-up", "action": TriageAction.ARCHIVE},
        {"category": None, "action": TriageAction.KEEP},
        {"category": None, "action": TriageAction.ARCHIVE},  # never without a label
    ],
)
async def test_executor_sends_doubtful_decisions_to_review(
    gmail: FakeGmail, rules: Rules, bad: dict[str, Any]
) -> None:
    executor = triage_executor(gmail, rules)
    outcome = await executor.execute("m1", decision(**bad))
    assert gmail.last_change() == ({REVIEW}, {"INBOX"})
    assert outcome.needs_review and outcome.error


async def test_agent_keep_means_label_and_archive(
    gmail: FakeGmail, rules: Rules
) -> None:
    executor = triage_executor(gmail, rules)
    await executor.execute("m1", decision(category="invoice", action=TriageAction.KEEP))
    assert gmail.last_change() == ({"invoice"}, {"INBOX"})


async def test_nothing_is_archived_if_its_label_is_not_available(
    gmail: FakeGmail, rules: Rules
) -> None:
    async def conflict(name: str) -> dict[str, Any]:
        raise GmailApiError(409, "exists")  # but it never shows up in the list

    gmail.create_label = conflict  # type: ignore[method-assign]
    outcome = await triage_executor(gmail, rules).execute(
        "m1", decision(category="invoice")
    )
    assert outcome.status == TriageStatus.FAILED and gmail.modified == []


# --- Agent output -------------------------------------------------------------------


def test_parse_structured_output() -> None:
    parsed = _parse(
        "m1",
        result_message(
            structured_output={
                "category": "invoice",
                "action": "archive",
                "mark_as_read": True,
                "confidence": 0.9,
                "reasoning": "Recibo de compra",
            }
        ),
    )
    assert parsed.action == TriageAction.ARCHIVE and parsed.confidence == 0.9


@pytest.mark.parametrize(
    "result",
    [
        None,
        result_message(is_error=True, subtype="error_max_turns"),
        result_message(result="not json"),
        result_message(structured_output={"action": "explode", "confidence": 2}),
    ],
)
def test_parse_rejects_missing_or_invalid_output(result: ResultMessage | None) -> None:
    with pytest.raises(AgentClassificationError):
        _parse("m1", result)


# --- Tools ------------------------------------------------------------------------------


async def test_read_tools_are_scoped_and_hide_actions(
    gmail: FakeGmail, actions: GmailActions, rules: Rules
) -> None:
    gmail.messages["m1"] = gmail_message("m1", "Hola", "Te escribo por lo del viernes")
    tools = build_triage_tools(
        gmail=cast(GmailClient, gmail),
        actions=actions,
        processing=EmailProcessingService([KeywordClassifier(rules)]),
        scope={"m1"},
    )
    by_name = {t.name: t for t in tools}
    assert set(by_name) == {
        "classify_by_keywords",
        "get_email_details",
        "list_available_labels",
    }

    details = await by_name["get_email_details"].handler({"gmail_id": "m1"})
    assert "Te escribo por lo del viernes" in details["content"][0]["text"]

    other = await by_name["get_email_details"].handler({"gmail_id": "m2"})
    assert other["is_error"]

    keywords = await by_name["classify_by_keywords"].handler({"gmail_id": "m1"})
    assert keywords["content"][0]["text"] == "No keyword rule matched."


async def test_action_tools_validate_labels(
    gmail: FakeGmail, actions: GmailActions, rules: Rules
) -> None:
    tools = build_triage_tools(
        gmail=cast(GmailClient, gmail),
        actions=actions,
        processing=EmailProcessingService([KeywordClassifier(rules)]),
        include_actions=True,
    )
    by_name = {t.name: t for t in tools}

    bad = await by_name["apply_label"].handler({"gmail_id": "m1", "label": "nope"})
    assert bad["is_error"] and not gmail.modified

    await by_name["apply_label"].handler({"gmail_id": "m1", "label": "invoice"})
    assert gmail.last_change() == ({"invoice"}, set())

    await by_name["move_to_spam"].handler({"gmail_id": "m1"})
    assert gmail.last_change() == ({"SPAM"}, {"INBOX"})


# --- Pipeline -------------------------------------------------------------------------


async def test_keyword_match_skips_the_agent(
    gmail: FakeGmail, actions: GmailActions, rules: Rules
) -> None:
    agent = FakeAgent(RuntimeError("must not be called"))
    outcome = await pipeline(agent, gmail, rules).triage(
        email("m1", "Tu factura de diciembre", ""), user_id="u1"
    )
    assert agent.calls == []
    assert outcome.decision and outcome.decision.source == DecisionSource.KEYWORD
    assert gmail.last_change() == ({"invoice"}, {"INBOX"})


async def test_unmatched_email_goes_to_the_agent(
    gmail: FakeGmail, actions: GmailActions, rules: Rules
) -> None:
    agent = FakeAgent(decision(category="personal", action=TriageAction.ARCHIVE))
    outcome = await pipeline(agent, gmail, rules).triage(
        email("m1", "Última oportunidad", "50% solo hoy"), user_id="u1"
    )
    assert agent.calls == ["m1"]
    assert outcome.status == TriageStatus.APPLIED
    assert outcome.source == DecisionSource.AGENT
    assert gmail.last_change() == ({"Personal"}, {"INBOX"})


async def test_a_failure_of_one_email_leaves_it_in_inbox(
    gmail: FakeGmail, rules: Rules
) -> None:
    agent = FakeAgent(AgentClassificationError("m1", "invalid output"))
    outcome = await pipeline(agent, gmail, rules).triage(
        email("m1", "Hola", "¿qué tal?"), user_id="u1"
    )
    assert outcome.status == TriageStatus.FAILED and outcome.run_id
    assert outcome.source == DecisionSource.AGENT and outcome.pending is None
    assert gmail.modified == []


async def test_claude_unavailable_is_raised_and_the_agent_is_not_called_again(
    gmail: FakeGmail, rules: Rules
) -> None:
    agent = FakeAgent(ClaudeAgentUnavailable(UnavailableCause.RATE_LIMIT))
    triage = pipeline(agent, gmail, rules)
    for gmail_id in ("m1", "m2"):
        with pytest.raises(ClaudeAgentUnavailable):
            await triage.triage(email(gmail_id, "Hola", ""), user_id="u1")
    assert agent.calls == ["m1"] and gmail.modified == []
    # The rules go on as usual.
    outcome = await triage.triage(email("m3", "Factura", ""), user_id="u1")
    assert outcome.status == TriageStatus.APPLIED
