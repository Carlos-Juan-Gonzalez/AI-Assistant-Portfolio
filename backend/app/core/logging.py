"""Structured logging for the whole backend (structlog on top of stdlib logging).

    from app.core.logging import get_logger
    log = get_logger(__name__)
    log.info("gmail.token.refreshed", expires_at=expiry)   # event name + key-values

Every record, ours or from libraries (uvicorn, httpx, SQLAlchemy), goes through
the same processors: context variables, level, logger name, `channel`, UTC
ISO timestamp, structured traceback and redaction of secrets. Output:

- stdout: everything, `console` (dev) or `json` (Docker) per LOG_FORMAT.
- <LOG_DIR>/agents.jsonl: only `channel=agent` records, JSON, rotating. The
  worker and the triage command have their own (agents-worker, agents-cli).

`channel` separates activity: `agent` (bound by agent_run), `worker`
(loggers under app.worker) and `app` (the rest).
"""

import logging
import logging.handlers
import re
import sys
from collections.abc import Mapping
from enum import StrEnum
from pathlib import Path
from typing import Literal

import structlog
from structlog.typing import EventDict, Processor, WrappedLogger

from app.core.config import settings

# One file per process: two processes must never rotate the same one.
AGENT_LOG_FILE = "agents.jsonl"  # API
WORKER_AGENT_LOG_FILE = "agents-worker.jsonl"
CLI_AGENT_LOG_FILE = "agents-cli.jsonl"
REDACTED = "[REDACTED]"


class LogChannel(StrEnum):
    APP = "app"
    AGENT = "agent"
    WORKER = "worker"


def get_logger(name: str | None = None) -> structlog.stdlib.BoundLogger:
    return structlog.stdlib.get_logger(name)


# --- Redaction -------------------------------------------------------------------------

# Keys whose value is never logged. "input_tokens"/"max_turns" are not matched:
# only a whole "token" segment at the end of the key is.
_SENSITIVE_KEY_RE = re.compile(
    r"(?:^|_)token$|api_?key|secret|passw(?:or)?d|authorization|cookie|credential",
    re.IGNORECASE,
)
# Secrets that may appear inside free text (error messages, tracebacks).
_SECRET_VALUE_RES = (
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/-]+=*"),
    re.compile(r"sk-ant-[A-Za-z0-9_-]+"),  # Anthropic API keys and OAuth tokens
    re.compile(r"ya29\.[A-Za-z0-9._-]+"),  # Google access tokens
    re.compile(r"1//[A-Za-z0-9._-]{20,}"),  # Google refresh tokens
)


def _redact_text(text: str) -> str:
    for pattern in _SECRET_VALUE_RES:
        text = pattern.sub(
            lambda m: (m.group(1) if m.groups() else "") + REDACTED, text
        )
    return text


def redact(value: object, key: str | None = None) -> object:
    """Copy of `value` without secrets (by key name and by value pattern)."""
    if key is not None and _SENSITIVE_KEY_RE.search(key):
        return REDACTED
    if isinstance(value, str):
        return _redact_text(value)
    if isinstance(value, Mapping):
        return {k: redact(v, str(k)) for k, v in value.items()}
    if isinstance(value, list | tuple | set | frozenset):
        return [redact(item) for item in value]
    return value


def redact_sensitive(
    _logger: WrappedLogger, _method: str, event: EventDict
) -> EventDict:
    return {key: redact(value, key) for key, value in event.items()}


# --- Channel ---------------------------------------------------------------------------


def _channel_for(logger_name: str | None) -> LogChannel:
    if logger_name and logger_name.startswith("app.worker"):
        return LogChannel.WORKER
    return LogChannel.APP


def add_channel(_logger: WrappedLogger, _method: str, event: EventDict) -> EventDict:
    if "channel" not in event:
        event["channel"] = _channel_for(event.get("logger"))
    return event


class ChannelFilter(logging.Filter):
    """Lets through only the records of one channel (structlog or stdlib ones)."""

    def __init__(self, channel: LogChannel) -> None:
        super().__init__()
        self._channel = channel

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, dict):  # from structlog: processors already ran
            channel = record.msg.get("channel")
        else:  # from a library: only the bound context is known yet
            channel = structlog.contextvars.get_contextvars().get("channel")
            channel = channel or _channel_for(record.name)
        return channel == self._channel


# --- Setup ---------------------------------------------------------------------------


def _shared_processors() -> list[Processor]:
    return [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        add_channel,
        structlog.stdlib.PositionalArgumentsFormatter(),
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
    ]


def _formatter(json: bool) -> structlog.stdlib.ProcessorFormatter:
    renderer: Processor
    if json:
        # Never include frame locals: they may hold tokens (e.g. during a refresh).
        tracebacks: Processor = structlog.processors.ExceptionRenderer(
            structlog.tracebacks.ExceptionDictTransformer(show_locals=False)
        )
        renderer = structlog.processors.JSONRenderer()
    else:
        tracebacks = structlog.processors.format_exc_info
        renderer = structlog.dev.ConsoleRenderer(colors=sys.stdout.isatty())
    return structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=_shared_processors(),
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            tracebacks,  # before redaction, so the traceback text is redacted too
            redact_sensitive,
            renderer,
        ],
    )


def setup_logging(
    *,
    level: str | None = None,
    log_format: Literal["console", "json"] | None = None,
    log_dir: Path | None = settings.log_dir,
    agent_log_file: str = AGENT_LOG_FILE,
) -> None:
    """Configure structlog and the root logger. Idempotent; call once per process."""
    level = (level or settings.log_level).upper()
    log_format = log_format or settings.log_format

    structlog.configure(
        processors=[
            structlog.stdlib.filter_by_level,
            *_shared_processors(),
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=False,  # keeps structlog.testing.capture_logs usable
    )

    stdout = logging.StreamHandler(sys.stdout)
    stdout.setFormatter(_formatter(json=log_format == "json"))
    handlers: list[logging.Handler] = [stdout]

    if log_dir is not None:
        log_dir.mkdir(parents=True, exist_ok=True)
        agent_file = logging.handlers.RotatingFileHandler(
            log_dir / agent_log_file,
            maxBytes=settings.log_file_max_bytes,
            backupCount=settings.log_file_backup_count,
            encoding="utf-8",
        )
        agent_file.setFormatter(_formatter(json=True))
        agent_file.addFilter(ChannelFilter(LogChannel.AGENT))
        handlers.append(agent_file)

    root = logging.getLogger()
    for handler in root.handlers[:]:
        root.removeHandler(handler)
        handler.close()
    for handler in handlers:
        root.addHandler(handler)
    root.setLevel(level)

    # Uvicorn installs its own handlers: route its records through ours instead.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uvicorn_logger = logging.getLogger(name)
        uvicorn_logger.handlers.clear()
        uvicorn_logger.propagate = True
    # SQL statements and one line per HTTP request only at DEBUG.
    noisy_level = logging.DEBUG if root.level <= logging.DEBUG else logging.WARNING
    for name in ("sqlalchemy.engine", "httpx"):
        logging.getLogger(name).setLevel(noisy_level)
    logging.getLogger("httpcore").setLevel(logging.WARNING)  # wire-level noise
