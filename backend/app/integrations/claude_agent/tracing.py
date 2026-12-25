"""Traceability of agent executions.

    with agent_run("email-triage", user_id=user_id, gmail_id=gmail_id) as run:
        ...                       # every log inside carries channel=agent, agent_id, run_id
        run.set_status(AgentRunStatus.NEEDS_REVIEW)

Logs `agent.run.started` and `agent.run.finished` (status, duration_ms). The
context is bound with contextvars, so it also reaches the tool handlers the SDK
runs in its own tasks, as long as the session is opened inside the block.

Tools wrapped with `logged_tool` log `tool.called` (arguments, redacted by the
logging pipeline), then `tool.completed` (status, duration, result summary) or
`tool.failed` (traceback). Filtering one run_id reconstructs the whole sequence.
"""

import time
from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Any
from uuid import uuid4

import structlog
from claude_agent_sdk import SdkMcpTool

from app.core.logging import LogChannel, get_logger

log = get_logger(__name__)

# Tool results are logged up to this length; tools with private content
# (e.g. the body of an email) are logged by size only.
MAX_RESULT_CHARS = 500


class AgentRunStatus(StrEnum):
    COMPLETED = "completed"
    NEEDS_REVIEW = "needs_review"
    FAILED = "failed"


@dataclass
class AgentRun:
    agent_id: str
    run_id: str
    status: AgentRunStatus = AgentRunStatus.COMPLETED
    fields: dict[str, object] = field(default_factory=dict)

    def set_status(self, status: AgentRunStatus, **fields: object) -> None:
        """Final status (and extra fields) reported by `agent.run.finished`."""
        self.status = status
        self.fields.update(fields)


def _elapsed_ms(start: float) -> int:
    return round((time.perf_counter() - start) * 1000)


@contextmanager
def agent_run(agent_id: str, **context: object) -> Generator[AgentRun]:
    run = AgentRun(agent_id=agent_id, run_id=uuid4().hex)
    with structlog.contextvars.bound_contextvars(
        channel=LogChannel.AGENT.value, agent_id=agent_id, run_id=run.run_id, **context
    ):
        log.info("agent.run.started")
        start = time.perf_counter()
        try:
            yield run
        except Exception as exc:
            # No traceback here: whoever handles the exception logs it once.
            log.error(
                "agent.run.finished",
                status=AgentRunStatus.FAILED,
                duration_ms=_elapsed_ms(start),
                error_type=type(exc).__name__,
                error=str(exc),
            )
            raise
        log.info(
            "agent.run.finished",
            status=run.status,
            duration_ms=_elapsed_ms(start),
            **run.fields,
        )


def _result_text(result: dict[str, Any]) -> str:
    return "\n".join(
        str(block.get("text", ""))
        for block in result.get("content", [])
        if isinstance(block, dict)
    )


def logged_tool(
    tool: SdkMcpTool[Any], *, log_result: bool = True, log_args: bool = True
) -> SdkMcpTool[Any]:
    """Same tool, with its calls logged.

    `log_result=False` logs only the result size (errors are always logged);
    `log_args=False` logs only the names of the arguments.
    """
    handler = tool.handler

    async def logged_handler(args: Any) -> dict[str, Any]:
        logged: dict[str, object] = (
            {"args": args} if log_args else {"arg_names": sorted(args)}
        )
        log.info("tool.called", tool=tool.name, **logged)
        start = time.perf_counter()
        try:
            result = await handler(args)
        except Exception:
            log.exception("tool.failed", tool=tool.name, duration_ms=_elapsed_ms(start))
            raise

        is_error = bool(result.get("is_error"))
        text = _result_text(result)
        summary: dict[str, object] = (
            {
                "result": text[:MAX_RESULT_CHARS],
                "result_truncated": len(text) > MAX_RESULT_CHARS,
            }
            if log_result or is_error
            else {"result_chars": len(text)}
        )
        (log.warning if is_error else log.info)(
            "tool.completed",
            tool=tool.name,
            status="error" if is_error else "ok",
            duration_ms=_elapsed_ms(start),
            **summary,
        )
        return result

    return replace(tool, handler=logged_handler)
