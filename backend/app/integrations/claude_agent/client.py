"""Connection to Claude through the Claude Agent SDK, with per-user session isolation.

Layout under ``data_dir``::

    config/                     CLAUDE_CONFIG_DIR of the subprocess (isolated from ~/.claude)
      projects/<workspace-key>/ session transcripts (*.jsonl), one folder per user workspace
    users/<user_id>/workspace/  cwd of the agent for that user

The SDK stores each session under the project folder derived from its ``cwd``.
Giving every user their own workspace therefore gives every user their own set
of sessions, and a session id is only resumed after checking it lives in the
caller's workspace.
"""

import os
import re
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any

from claude_agent_sdk import (
    ClaudeAgentOptions,
    ClaudeSDKClient,
    SDKSessionInfo,
    SessionMessage,
    delete_session,
    get_session_info,
    get_session_messages,
    list_sessions,
)

from app.core.config import Settings
from app.core.logging import get_logger
from app.integrations.claude_agent.exceptions import (
    AgentSessionNotFound,
    ClaudeAgentNotConfigured,
    ClaudeAgentUnavailable,
    InvalidUserId,
    UnavailableCause,
)

log = get_logger(__name__)

# Letters, digits, "-" and "_": covers UUIDs and integer ids, rules out path traversal.
_USER_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _auth_env(oauth_token: str | None, api_key: str | None) -> dict[str, str] | None:
    """Env vars that authenticate the subprocess, or None if nothing is configured.

    Exactly one credential is passed and the other is blanked, so a variable
    inherited from the host environment cannot silently take precedence.
    The subscription token wins when both are set, to avoid unexpected API billing.
    """
    if oauth_token:
        return {"CLAUDE_CODE_OAUTH_TOKEN": oauth_token, "ANTHROPIC_API_KEY": ""}
    if api_key:
        return {"ANTHROPIC_API_KEY": api_key, "CLAUDE_CODE_OAUTH_TOKEN": ""}
    return None


class ClaudeAgentClient:
    def __init__(
        self,
        *,
        oauth_token: str | None,
        api_key: str | None = None,
        data_dir: Path,
        model: str | None = None,
    ) -> None:
        self._auth_env = _auth_env(oauth_token, api_key)
        self._data_dir = data_dir.resolve()
        self._config_dir = self._data_dir / "config"
        self._users_dir = self._data_dir / "users"
        self._model = model

        self._config_dir.mkdir(parents=True, exist_ok=True)
        self._users_dir.mkdir(parents=True, exist_ok=True)
        # The SDK's session helpers (list/get/delete) only read CLAUDE_CONFIG_DIR
        # from the process environment, so it has to be set process-wide to match
        # the directory the subprocess writes to.
        os.environ["CLAUDE_CONFIG_DIR"] = str(self._config_dir)

    # ------------------------------------------------------------------ users

    def workspace_for(self, user_id: str) -> Path:
        """Working directory of the agent for ``user_id`` (created on demand)."""
        if not _USER_ID_RE.fullmatch(user_id):
            raise InvalidUserId(user_id)
        workspace = self._users_dir / user_id / "workspace"
        workspace.mkdir(parents=True, exist_ok=True)
        return workspace

    # ---------------------------------------------------------------- options

    def options_for(
        self,
        user_id: str,
        *,
        session_id: str | None = None,
        **overrides: Any,
    ) -> ClaudeAgentOptions:
        """Base options for a user. ``overrides`` are any ClaudeAgentOptions fields
        (system_prompt, allowed_tools, mcp_servers, ...) set by the future agents."""
        if self._auth_env is None:
            raise ClaudeAgentNotConfigured

        workspace = self.workspace_for(user_id)
        if session_id is not None:
            self._ensure_owned(user_id, session_id)

        options = ClaudeAgentOptions(
            cwd=str(workspace),
            resume=session_id,
            model=self._model,
            # Do not load CLAUDE.md / settings from the host user or the repo.
            setting_sources=[],
            # No tools until an agent explicitly enables them.
            tools=[],
            env={**self._auth_env, "CLAUDE_CONFIG_DIR": str(self._config_dir)},
        )
        return replace(options, **overrides)

    @asynccontextmanager
    async def connect(
        self,
        user_id: str,
        *,
        session_id: str | None = None,
        **overrides: Any,
    ) -> AsyncGenerator[ClaudeSDKClient]:
        """Open a connected ClaudeSDKClient for a user; new session if ``session_id`` is None."""
        options = self.options_for(user_id, session_id=session_id, **overrides)
        client = ClaudeSDKClient(options=options)
        try:
            await client.connect()
        except Exception as exc:
            # Nothing was asked yet: whatever fails here is not the request's
            # fault. (The SDK raises plain exceptions for some start failures.)
            log.warning("claude.session.failed", error_type=type(exc).__name__)
            raise ClaudeAgentUnavailable(
                UnavailableCause.PROCESS, "Claude Code could not start"
            ) from exc
        log.debug(
            "claude.session.connected",
            user_id=user_id,
            resumed_session_id=session_id,
            model=options.model,
            tools=options.allowed_tools,
        )
        try:
            yield client
        finally:
            await client.disconnect()
            log.debug("claude.session.disconnected", user_id=user_id)

    # --------------------------------------------------------------- sessions

    def list_sessions(self, user_id: str, *, limit: int | None = None) -> list[SDKSessionInfo]:
        return list_sessions(
            directory=str(self.workspace_for(user_id)),
            limit=limit,
            include_worktrees=False,
        )

    def get_session(self, user_id: str, session_id: str) -> SDKSessionInfo:
        return self._ensure_owned(user_id, session_id)

    def get_messages(
        self,
        user_id: str,
        session_id: str,
        *,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[SessionMessage]:
        self._ensure_owned(user_id, session_id)
        return get_session_messages(
            session_id,
            directory=str(self.workspace_for(user_id)),
            limit=limit,
            offset=offset,
        )

    def delete_session(self, user_id: str, session_id: str) -> None:
        self._ensure_owned(user_id, session_id)
        delete_session(session_id, directory=str(self.workspace_for(user_id)))

    def _ensure_owned(self, user_id: str, session_id: str) -> SDKSessionInfo:
        info = get_session_info(session_id, directory=str(self.workspace_for(user_id)))
        if info is None:
            raise AgentSessionNotFound(session_id)
        return info


def create_claude_agent_client(config: Settings) -> ClaudeAgentClient:
    """Starts no subprocess: each session opens its own (connect)."""
    token, api_key = config.claude_code_oauth_token, config.anthropic_api_key
    return ClaudeAgentClient(
        oauth_token=token.get_secret_value() if token else None,
        api_key=api_key.get_secret_value() if api_key else None,
        data_dir=config.claude_agent_data_dir,
        model=config.claude_agent_model,
    )
