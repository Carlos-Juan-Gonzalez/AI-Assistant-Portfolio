"""Connection check: opens a session for a test user and sends one short prompt.

    uv run python -m app.integrations.claude_agent.check [user_id]
"""

import asyncio
import sys

from claude_agent_sdk import AssistantMessage, ResultMessage, TextBlock

from app.core.config import settings
from app.core.logging import get_logger, setup_logging
from app.integrations.claude_agent.client import ClaudeAgentClient

log = get_logger(__name__)


async def main(user_id: str) -> None:
    agent = ClaudeAgentClient(
        oauth_token=settings.claude_code_oauth_token.get_secret_value()
        if settings.claude_code_oauth_token
        else None,
        api_key=settings.anthropic_api_key.get_secret_value()
        if settings.anthropic_api_key
        else None,
        data_dir=settings.claude_agent_data_dir,
        model=settings.claude_agent_model,
    )
    async with agent.connect(user_id, max_turns=1) as client:
        await client.query("Reply with exactly: pong")
        async for message in client.receive_response():
            if isinstance(message, AssistantMessage):
                text = "".join(b.text for b in message.content if isinstance(b, TextBlock))
                log.info("check.assistant_reply", text=text)
            elif isinstance(message, ResultMessage):
                log.info(
                    "check.result",
                    session_id=message.session_id,
                    is_error=message.is_error,
                )

    log.info(
        "check.sessions",
        user_id=user_id,
        session_ids=[s.session_id for s in agent.list_sessions(user_id)],
    )


if __name__ == "__main__":
    setup_logging(log_dir=None)
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "check"))
