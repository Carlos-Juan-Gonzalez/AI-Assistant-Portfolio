"""Triage runs without the agent: dry-run safety, processed emails, limit, snapshots."""

from typing import Any, cast

import pytest
import structlog
from structlog.testing import capture_logs

from app.core.config import Settings, settings
from app.integrations.gmail.client import GmailClient
from app.modules.email_processing import triage as triage_module
from app.modules.email_processing.run_mode import RunMode, resolve_run_mode
from app.modules.email_processing.schemas import (
    DecisionSource,
    TriageAction,
    TriageStatus,
)
from app.modules.email_processing.triage import build_triage_pipeline
from app.modules.email_processing.triage_service import TriageService
from app.test.unit.fakes import (
    REVIEW,
    FakeGmail,
    FakeResultRepository,
    FakeRuleRepository,
    FakeRunLock,
    WriteForbiddenGmail,
    as_result_repository,
    as_rule_repository,
    as_run_lock,
    decision,
    email,
    pipeline,
    rule,
    signal,
    triage_executor,
)

INVOICE = rule("invoice", "factura", id=1)
MEETING = rule("meeting", "reunión", id=2)


def config(*, apply: bool) -> Settings:
    return settings.model_copy(update={"email_triage_apply_keyword_actions": apply})


def service(
    gmail: FakeGmail,
    *,
    apply: bool,
    rules: FakeRuleRepository | None = None,
    results: FakeResultRepository | None = None,
    lock: FakeRunLock | None = None,
) -> TriageService:
    return TriageService(
        gmail=cast(GmailClient, gmail),
        rules=as_rule_repository(rules or FakeRuleRepository([INVOICE])),
        results=as_result_repository(results or FakeResultRepository()),
        lock=as_run_lock(lock or FakeRunLock()),
        config=config(apply=apply),
    )


def mailbox(cls: type[FakeGmail] = FakeGmail, **subjects: str) -> FakeGmail:
    gmail = cls()
    for gmail_id, subject in subjects.items():
        gmail.add(gmail_id, subject)
    return gmail


# --- Run mode: decided once ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("requested_dry_run", "apply", "dry_run", "forced"),
    [
        (True, False, True, False),
        (False, False, True, True),  # the setting wins over the request
        (True, True, True, False),
        (False, True, False, False),
    ],
)
def test_resolve_run_mode(
    requested_dry_run: bool, apply: bool, dry_run: bool, forced: bool
) -> None:
    mode = resolve_run_mode(requested_dry_run, config(apply=apply))
    assert (mode.dry_run, mode.forced) == (dry_run, forced)


def test_dry_run_pipeline_never_builds_a_gmail_writer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def no_writer(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("GmailWriter built for a dry run")

    monkeypatch.setattr(triage_module, "GmailWriter", no_writer)
    gmail = cast(GmailClient, WriteForbiddenGmail())
    dry = RunMode(requested_dry_run=True, rules_dry_run=True, agent_dry_run=True)
    built = build_triage_pipeline(gmail=gmail, rules=[INVOICE], mode=dry)
    assert built.rules_dry_run
    real = RunMode(requested_dry_run=False, rules_dry_run=False, agent_dry_run=True)
    with pytest.raises(AssertionError):
        build_triage_pipeline(gmail=gmail, rules=[INVOICE], mode=real)


# --- Planning and dry runs never write ---------------------------------------------------------


async def test_planning_only_reads_even_when_labels_are_missing() -> None:
    gmail = WriteForbiddenGmail()
    executor = triage_executor(gmail, [INVOICE], dry_run=True)

    outcome = await executor.execute(
        "m1",
        decision(
            category="invoice",
            action=TriageAction.TRASH,
            mark_as_read=True,
            source=DecisionSource.KEYWORD,
        ),
    )

    assert gmail.write_attempts == []
    assert outcome.status == TriageStatus.DRY_RUN and outcome.dry_run
    assert outcome.added_labels == ["Assistant/Trash", "invoice"]
    assert outcome.removed_labels == ["INBOX", "UNREAD"]
    # Neither label exists yet: a real run would create them.
    assert outcome.labels_to_create == ["Assistant/Trash", "invoice"]


async def test_dry_run_review_plan_does_not_write() -> None:
    gmail = WriteForbiddenGmail()
    executor = triage_executor(gmail, [INVOICE], dry_run=True)
    outcome = await executor.send_unmatched("m1", "agent failed")
    assert gmail.write_attempts == []
    assert outcome.status == TriageStatus.NEEDS_REVIEW
    assert outcome.labels_to_create == ["Assistant/Review"]


async def test_keyword_match_in_dry_run_plans_without_writing() -> None:
    gmail = WriteForbiddenGmail()
    outcome = await pipeline(None, gmail, [INVOICE], dry_run=True).triage(
        email("m1", "Tu factura", ""), user_id="me"
    )
    assert gmail.write_attempts == []
    assert outcome.status == TriageStatus.DRY_RUN
    assert outcome.decision and outcome.decision.source == DecisionSource.KEYWORD
    assert outcome.classification and outcome.classification.rule_id == 1
    assert outcome.added_labels == ["invoice"]
    assert outcome.removed_labels == ["INBOX"]


async def test_keyword_only_no_match_goes_to_review() -> None:
    gmail = FakeGmail()
    outcome = await pipeline(None, gmail, [INVOICE], dry_run=False).triage(
        email("m1", "Hola", "¿qué tal?"), user_id="me"
    )
    assert gmail.last_change() == ({REVIEW}, {"INBOX"})  # still unread
    assert len(gmail.modified) == 1
    assert outcome.status == TriageStatus.NEEDS_REVIEW and outcome.decision is None


async def test_setting_false_forces_dry_run_even_if_a_real_run_is_requested() -> None:
    gmail = mailbox(WriteForbiddenGmail, m1="Factura de enero", m2="Hola")
    results = FakeResultRepository()

    report = await service(gmail, apply=False, results=results).run(dry_run=False)

    assert cast(WriteForbiddenGmail, gmail).write_attempts == []
    assert report.dry_run and report.dry_run_forced and not report.requested_dry_run
    assert [r.status for r in report.results] == [
        TriageStatus.DRY_RUN,
        TriageStatus.NEEDS_REVIEW,
    ]
    assert all(row.dry_run for row in results.rows)
    assert report.results[0].added_labels == ["invoice"]
    assert report.results[0].labels_to_create == ["invoice"]


async def test_requested_dry_run_does_not_write_with_the_setting_on() -> None:
    gmail = mailbox(WriteForbiddenGmail, m1="Factura")
    report = await service(gmail, apply=True).run(dry_run=True)
    assert cast(WriteForbiddenGmail, gmail).write_attempts == []
    assert report.dry_run and not report.dry_run_forced


async def test_real_run_applies_when_the_setting_allows_it() -> None:
    gmail = mailbox(m1="Factura", m2="Hola")
    report = await service(gmail, apply=True).run(dry_run=False)

    assert not report.dry_run
    assert [r.status for r in report.results] == [
        TriageStatus.APPLIED,
        TriageStatus.NEEDS_REVIEW,
    ]
    assert gmail.inbox() == set() and len(gmail.modified) == 2
    assert gmail.label_names("m1") == {"invoice", "UNREAD"}  # never marked as read
    assert gmail.label_names("m2") == {REVIEW, "UNREAD"}
    assert report.results[0].source == DecisionSource.KEYWORD
    assert report.results[1].source == DecisionSource.NONE


# --- Processed emails, reprocess and limit ---------------------------------------------------


async def test_applied_emails_are_skipped_and_dry_runs_block_nothing() -> None:
    gmail = mailbox(m1="Factura", m2="Hola")
    results = FakeResultRepository()

    first = await service(gmail, apply=False, results=results).run()  # dry
    second = await service(gmail, apply=False, results=results).run()  # dry again
    assert first.summary.processed == second.summary.processed == 2

    await service(gmail, apply=True, results=results).run(dry_run=False)  # both applied
    for message in gmail.messages.values():  # the user moves them back
        message["labelIds"].append("INBOX")
    after = await service(gmail, apply=True, results=results).run(dry_run=False)
    assert after.skipped_gmail_ids == ["m1", "m2"]
    assert after.summary.model_dump() == {
        "examined": 2,
        "processed": 0,
        "skipped": 2,
        "matched": 0,
        "no_match": 0,
        "failed": 0,
    }

    again = await service(gmail, apply=True, results=results).run(
        dry_run=False, reprocess=True
    )
    assert again.summary.skipped == 0 and again.summary.processed == 2


async def test_limit_counts_processed_emails_not_examined_references() -> None:
    gmail = mailbox(
        m1="Factura 1", m2="Factura 2", m3="Hola", m4="Factura 4", m5="Otro"
    )
    results = FakeResultRepository()
    await service(gmail, apply=True, results=results).run(limit=2, dry_run=False)
    for id in ("m1", "m2"):  # back in INBOX by hand
        gmail.messages[id]["labelIds"].append("INBOX")

    report = await service(gmail, apply=True, results=results).run(
        limit=2, dry_run=False
    )

    assert report.skipped_gmail_ids == ["m1", "m2"]  # skipped: not counted by limit
    assert [r.gmail_id for r in report.results] == ["m3", "m4"]
    assert report.summary.model_dump() == {
        "examined": 4,
        "processed": 2,
        "skipped": 2,
        "matched": 1,
        "no_match": 1,
        "failed": 0,
    }


async def test_a_failing_email_is_recorded_and_the_run_continues() -> None:
    gmail = mailbox(m1="Factura", m2="Factura")
    del gmail.messages["m1"]["payload"]["body"]  # still lists, but cannot be read
    gmail.messages["m1"]["payload"]["parts"] = [
        {"mimeType": "text/plain", "body": {"data": "@@"}}
    ]

    report = await service(gmail, apply=False).run()

    assert [r.status for r in report.results] == [
        TriageStatus.FAILED,
        TriageStatus.DRY_RUN,
    ]
    assert report.results[0].error and report.summary.failed == 1


# --- Rule snapshot ---------------------------------------------------------------------------


async def test_rule_changes_during_a_run_do_not_affect_it() -> None:
    gmail = mailbox(m1="Factura", m2="Reunión el lunes")
    rules = FakeRuleRepository([INVOICE])
    read_message = gmail.get_message

    async def get_message_and_edit_rules(
        gmail_id: str, **kwargs: Any
    ) -> dict[str, Any]:
        rules.rules.append(MEETING)  # someone adds a rule mid-run
        return await read_message(gmail_id, **kwargs)

    gmail.get_message = get_message_and_edit_rules  # type: ignore[method-assign]

    report = await service(gmail, apply=False, rules=rules).run()
    assert [r.status for r in report.results] == [
        TriageStatus.DRY_RUN,
        TriageStatus.NEEDS_REVIEW,
    ]
    assert rules.loads == 1

    next_run = await service(gmail, apply=False, rules=rules).run()
    assert [r.category for r in next_run.results] == ["invoice", "meeting"]


# --- Logging -----------------------------------------------------------------------------------


async def test_run_events_carry_batch_id_and_no_email_content() -> None:
    gmail = mailbox(m1="Factura secreta", m2="Hola")
    with capture_logs(processors=[structlog.contextvars.merge_contextvars]) as logs:
        report = await service(gmail, apply=False).run(dry_run=False)

    names = [entry["event"] for entry in logs]
    assert names[0] == "triage.run.started" and names[-1] == "triage.run.finished"
    started, finished = logs[0], logs[-1]
    assert started["dry_run"] and started["dry_run_forced"]
    assert finished["processed"] == 2 and finished["matched"] == 1
    saved = [entry for entry in logs if entry["event"] == "triage.result.saved"]
    assert {entry["gmail_id"] for entry in saved} == {"m1", "m2"}
    assert {entry["batch_id"] for entry in logs} == {report.batch_id}
    assert "secreta" not in repr(logs) and "tienda.test" not in repr(logs)


async def test_matched_sender_is_stored_but_never_logged() -> None:
    gmail = mailbox(m1="Asunto privado")
    rules = FakeRuleRepository(
        [rule("shop", signal("hola@tienda.test", type="sender"), id=1)]
    )
    with capture_logs(processors=[structlog.contextvars.merge_contextvars]) as logs:
        report = await service(gmail, apply=False, rules=rules).run()

    [result] = report.results
    assert [m.model_dump(mode="json") for m in result.matched_keywords] == [
        {
            "keyword": "hola@tienda.test",
            "field": "sender",
            "count": 1,
            "type": "sender",
            "strength": "strong",
        }
    ]
    assert result.reasoning == "keyword rule 'shop' matched: strong sender in sender"
    assert "tienda.test" not in repr(logs) and "privado" not in repr(logs)
