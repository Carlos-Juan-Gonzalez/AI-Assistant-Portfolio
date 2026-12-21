"""Agent tools (Claude Agent SDK, in-process MCP) to manage keyword rules.

The agent can read the rules and PROPOSE changes; it can never apply them.
Each proposal stays pending until the user approves it
(KeywordRulesService.approve), e.g. from the future frontend.

Usage:
    server = build_keyword_tools_server(rules_service, proposed_by="agent:triage")
    agent.connect(
        user_id,
        mcp_servers={KEYWORD_TOOLS_SERVER: server},
        allowed_tools=KEYWORD_TOOL_NAMES,
    )
"""

from typing import Any

from claude_agent_sdk import McpSdkServerConfig, SdkMcpTool, create_sdk_mcp_server, tool
from mcp.types import ToolAnnotations
from pydantic import ValidationError

from app.integrations.claude_agent.tracing import logged_tool
from app.modules.email_processing.schemas import KeywordChangeRequest
from app.modules.email_processing.service import KeywordRulesService

KEYWORD_TOOLS_SERVER = "email_keywords"
KEYWORD_TOOL_NAMES = [
    f"mcp__{KEYWORD_TOOLS_SERVER}__list_keyword_rules",
    f"mcp__{KEYWORD_TOOLS_SERVER}__propose_keyword_change",
]

_PROPOSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "label": {
            "type": "string",
            "description": "Rule label (e.g. 'invoice'). A new label creates a new rule.",
        },
        "add": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Keywords or short phrases to add.",
        },
        "remove": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Keywords to remove.",
        },
        "reason": {
            "type": "string",
            "description": "Why the change is useful; shown to the user when reviewing it.",
        },
    },
    "required": ["label", "reason"],
}


def _text(text: str, *, is_error: bool = False) -> dict[str, Any]:
    result: dict[str, Any] = {"content": [{"type": "text", "text": text}]}
    if is_error:
        result["is_error"] = True
    return result


def build_keyword_tools(
    service: KeywordRulesService, *, proposed_by: str
) -> list[SdkMcpTool[Any]]:
    @tool(
        "list_keyword_rules",
        "List the current keyword rules used to classify emails.",
        {},
        annotations=ToolAnnotations(readOnlyHint=True),
    )
    async def list_keyword_rules(_args: dict[str, Any]) -> dict[str, Any]:
        lines = [
            f"- {rule.label} (fields: {', '.join(rule.fields)}): {', '.join(rule.keywords)}"
            for rule in await service.list_rules()
        ]
        return _text("\n".join(lines) or "No rules defined.")

    @tool(
        "propose_keyword_change",
        "Propose adding/removing keywords of an email classification rule. "
        "The change is NOT applied: it is stored as a proposal for the user to approve.",
        _PROPOSE_SCHEMA,
    )
    async def propose_keyword_change(args: dict[str, Any]) -> dict[str, Any]:
        try:
            change = KeywordChangeRequest.model_validate(args)
        except ValidationError as exc:
            return _text(f"Invalid proposal: {exc}", is_error=True)

        proposal = service.propose(change, proposed_by=proposed_by)
        preview = await service.preview(proposal)
        return _text(
            f"Proposal {proposal.id} saved and pending user approval (not applied yet).\n"
            f"Rule '{proposal.label}': +{proposal.add} -{proposal.remove}\n"
            f"Keywords if approved: {preview or '(group left empty and inactive)'}"
        )

    return [logged_tool(list_keyword_rules), logged_tool(propose_keyword_change)]


def build_keyword_tools_server(
    service: KeywordRulesService, *, proposed_by: str
) -> McpSdkServerConfig:
    return create_sdk_mcp_server(
        KEYWORD_TOOLS_SERVER,
        tools=build_keyword_tools(service, proposed_by=proposed_by),
    )
