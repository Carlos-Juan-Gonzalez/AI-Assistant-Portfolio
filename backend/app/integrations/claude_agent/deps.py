from typing import Annotated

from fastapi import Depends, Request

from app.integrations.claude_agent.client import ClaudeAgentClient


def get_claude_agent(request: Request) -> ClaudeAgentClient:
    # Single instance, created in the lifespan of app/api/main.py.
    return request.app.state.claude_agent


ClaudeAgentDep = Annotated[ClaudeAgentClient, Depends(get_claude_agent)]
