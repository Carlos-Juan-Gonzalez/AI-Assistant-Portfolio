import json
import logging
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
import structlog
from claude_agent_sdk import tool
from structlog.testing import capture_logs
from structlog.typing import EventDict

from app.core.logging import (
    AGENT_LOG_FILE,
    REDACTED,
    get_logger,
    redact,
    setup_logging,
)
from app.integrations.claude_agent.exceptions import ClaudeAgentUnavailable
from app.integrations.claude_agent.tracing import (
    AgentRunStatus,
    agent_run,
    logged_tool,
)
from app.integrations.gmail.client import GmailClient
from app.integrations.gmail.exceptions import GmailApiError, GmailUnavailable
from app.modules.email_processing.actions import GmailLabels, GmailWriter
from app.modules.email_processing.rules.keyword_rules import KeywordRule
from app.test.unit.fakes import FakeAgent, FakeGmail, decision, email, pipeline

CONTEXT = [structlog.contextvars.merge_contextvars]


def events(logs: list[EventDict], name: str) -> list[EventDict]:
    return [entry for entry in logs if entry["event"] == name]


# --- Redaction -------------------------------------------------------------------------


def test_redact_by_key_and_by_value() -> None:
    value = {
        "access_token": "abc",
        "api_key": "k",
        "headers": {"Authorization": "Bearer ya29.secret"},
        "error": "refresh failed for 1//0gABCDEFGHIJKLMNOPQRSTUVWXYZ",
        "note": "key sk-ant-oat01-xyz leaked",
        "usage": {"input_tokens": 10, "output_tokens": 5},
        "gmail_id": "m1",
    }
    assert redact(value) == {
        "access_token": REDACTED,
        "api_key": REDACTED,
        "headers": {"Authorization": REDACTED},
        "error": f"refresh failed for {REDACTED}",
        "note": f"key {REDACTED} leaked",
        "usage": {"input_tokens": 10, "output_tokens": 5},
        "gmail_id": "m1",
    }


def test_redact_bearer_inside_text_keeps_prefix() -> None:
    assert redact("GET /x Bearer abc.def") == f"GET /x Bearer {REDACTED}"


# --- setup_logging: agent file ------------------------------------------------------------


@pytest.fixture
def restore_logging() -> Iterator[None]:
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    yield
    for handler in root.handlers[:]:
        root.removeHandler(handler)
        handler.close()
    for handler in handlers:
        root.addHandler(handler)
    root.setLevel(level)
    structlog.reset_defaults()


def test_agent_file_gets_only_agent_channel_as_redacted_json(
    tmp_path: Path, restore_logging: None
) -> None:
    setup_logging(level="INFO", log_format="json", log_dir=tmp_path)
    log = get_logger("app.test")

    log.info("app.event")
    with agent_run("tester", gmail_id="m1"):
        log.info("inside", oauth_token="secret-value")
        logging.getLogger("third.party").warning("library record")

    lines = (tmp_path / AGENT_LOG_FILE).read_text(encoding="utf-8").splitlines()
    records = [json.loads(line) for line in lines]
    assert [r["event"] for r in records] == [
        "agent.run.started",
        "inside",
        "library record",
        "agent.run.finished",
    ]
    assert {r["channel"] for r in records} == {"agent"}
    assert len({r["run_id"] for r in records}) == 1
    inside = records[1]
    assert inside["oauth_token"] == REDACTED
    assert inside["gmail_id"] == "m1" and inside["agent_id"] == "tester"
    assert {"timestamp", "level", "logger"} <= inside.keys()


def test_json_tracebacks_omit_frame_locals(
    tmp_path: Path, restore_logging: None
) -> None:
    setup_logging(level="INFO", log_format="json", log_dir=tmp_path)
    with agent_run("tester"):
        access_token = "ya29-no-pattern-but-local"  # noqa: F841 - must not be logged
        try:
            raise RuntimeError("refresh failed")
        except RuntimeError:
            get_logger("app.test").exception("failed")

    text = (tmp_path / AGENT_LOG_FILE).read_text(encoding="utf-8")
    failed = next(json.loads(line) for line in text.splitlines() if '"failed"' in line)
    (exception,) = failed["exception"]
    assert exception["exc_value"] == "refresh failed"
    assert "locals" not in exception["frames"][0]
    assert "ya29-no-pattern-but-local" not in text


# --- agent_run and logged_tool ---------------------------------------------------------


async def test_agent_run_reports_status_and_failure() -> None:
    with capture_logs(processors=CONTEXT) as logs:
        with agent_run("tester") as run:
            run.set_status(AgentRunStatus.NEEDS_REVIEW, reason="low confidence")
        with pytest.raises(RuntimeError), agent_run("tester"):
            raise RuntimeError("boom")

    ok, failed = events(logs, "agent.run.finished")
    assert ok["status"] == "needs_review" and ok["reason"] == "low confidence"
    assert failed["status"] == "failed" and failed["error"] == "boom"
    assert failed["log_level"] == "error" and "duration_ms" in failed


async def test_logged_tool_logs_calls_results_and_failures() -> None:
    @tool("echo", "Echo", {"text": str})
    async def echo(args: dict[str, Any]) -> dict[str, Any]:
        if args["text"] == "fail":
            raise ValueError("bad input")
        return {"content": [{"type": "text", "text": args["text"]}]}

    public, private = logged_tool(echo), logged_tool(echo, log_result=False)
    with capture_logs(processors=CONTEXT) as logs, agent_run("tester"):
        await public.handler({"text": "hola"})
        await private.handler({"text": "cuerpo privado"})
        with pytest.raises(ValueError):
            await public.handler({"text": "fail"})

    called = events(logs, "tool.called")
    assert [c["args"] for c in called] == [
        {"text": "hola"},
        {"text": "cuerpo privado"},
        {"text": "fail"},
    ]
    completed = events(logs, "tool.completed")
    assert completed[0]["result"] == "hola" and completed[0]["status"] == "ok"
    assert "result" not in completed[1] and completed[1]["result_chars"] == 14
    (failed,) = events(logs, "tool.failed")
    assert failed["exc_info"] is True and failed["tool"] == "echo"
    assert len({entry["run_id"] for entry in logs}) == 1


# --- Triage pipeline -------------------------------------------------------------------


async def test_agent_triage_is_traceable_by_run_id(
    gmail: FakeGmail, rules: tuple[KeywordRule, ...]
) -> None:
    agent = FakeAgent(decision(category="invoice", confidence=0.9, reasoning="recibo"))
    with capture_logs(processors=CONTEXT) as logs:
        await pipeline(agent, gmail, rules).triage_many(
            [email("m1", "Hola", "nada que ver")], user_id="u1"
        )

    run_logs = [entry for entry in logs if "run_id" in entry]
    assert [entry["event"] for entry in run_logs] == [
        "agent.run.started",
        "gmail.label.created",
        "triage.applied",
        "agent.run.finished",
    ]
    applied = events(logs, "triage.applied")[0]
    assert applied["channel"] == "agent" and applied["gmail_id"] == "m1"
    assert applied["category"] == "invoice" and applied["action"] == "keep"
    assert applied["confidence"] == 0.9 and applied["reasoning"] == "recibo"
    assert run_logs[-1]["status"] == "completed"
    assert len({entry["batch_id"] for entry in logs}) == 1
    assert events(logs, "triage.batch.finished")[0]["applied_count"] == 1


async def test_agent_failure_logs_traceback_once_and_failed_status(
    gmail: FakeGmail, rules: tuple[KeywordRule, ...]
) -> None:
    agent = FakeAgent(ClaudeAgentUnavailable("CLI not found"))
    with capture_logs(processors=CONTEXT) as logs:
        await pipeline(agent, gmail, rules).triage(
            email("m1", "Hola", "x"), user_id="u1"
        )

    assert [e["event"] for e in logs if e.get("exc_info")] == [
        "agent.classification.failed"
    ]
    assert events(logs, "agent.run.finished")[0]["status"] == "failed"
    assert events(logs, "triage.flagged_for_review")[0]["reason"] == "CLI not found"


# --- Gmail retries (tenacity) -------------------------------------------------------------


class _Tokens:
    async def get_access_token(self, *, stale_token: str | None = None) -> str:
        return "token"


def gmail_client(responses: list[httpx.Response]) -> tuple[GmailClient, list[str]]:
    calls: list[str] = []
    queue = iter(responses)

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.method)
        return next(queue)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return GmailClient(http=http, tokens=cast(Any, _Tokens()), backoff_seconds=0), calls


async def test_non_idempotent_request_is_not_retried_on_5xx() -> None:
    client, calls = gmail_client([httpx.Response(503), httpx.Response(200, json={})])
    with pytest.raises(GmailUnavailable):
        await client.create_label("X")
    assert calls == ["POST"]


async def test_non_idempotent_request_is_retried_on_429_and_logged() -> None:
    client, calls = gmail_client(
        [httpx.Response(429), httpx.Response(200, json={"id": "L1", "name": "X"})]
    )
    with capture_logs() as logs:
        assert (await client.create_label("X"))["id"] == "L1"
    assert calls == ["POST", "POST"]
    (retry,) = events(logs, "gmail.request.retrying")
    assert retry["attempt"] == 1 and retry["path"] == "/labels"


async def test_label_conflict_reloads_instead_of_failing() -> None:
    fake = FakeGmail()

    async def conflict(name: str) -> dict[str, Any]:
        fake.labels.append({"id": "Label_X", "name": name, "type": "user"})
        raise GmailApiError(409, "Label name exists or conflicts")

    fake.create_label = conflict  # type: ignore[method-assign]
    writer = GmailWriter(cast(GmailClient, fake), GmailLabels(cast(GmailClient, fake)))
    assert await writer.ensure_label("Assistant/Review") == "Label_X"
