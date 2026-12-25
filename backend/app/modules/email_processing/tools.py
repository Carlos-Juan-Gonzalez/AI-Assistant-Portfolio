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

from collections.abc import Iterable
from typing import Any

from claude_agent_sdk import McpSdkServerConfig, SdkMcpTool, create_sdk_mcp_server, tool
from mcp.types import ToolAnnotations
from pydantic import ValidationError

from app.integrations.claude_agent.tracing import logged_tool
from app.modules.email_processing.schemas import (
    KeywordChangeRequest,
    Signal,
    SignalStrength,
    SignalType,
)
from app.modules.email_processing.service import KeywordRulesService

KEYWORD_TOOLS_SERVER = "email_keywords"
KEYWORD_TOOL_NAMES = [
    f"mcp__{KEYWORD_TOOLS_SERVER}__list_keyword_rules",
    f"mcp__{KEYWORD_TOOLS_SERVER}__propose_keyword_change",
]

_REF_PROPERTIES: dict[str, Any] = {
    "type": {
        "type": "string",
        "enum": [t.value for t in SignalType],
        "description": "text: whole word or phrase in the subject or body. "
        "sender: exact address (a@b.com) or domain with its subdomains (b.com).",
    },
    "value": {"type": "string"},
}
_SIGNAL_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        **_REF_PROPERTIES,
        "strength": {
            "type": "string",
            "enum": [s.value for s in SignalStrength],
            "description": "strong: enough on its own. weak: enough in the subject; "
            "elsewhere it needs another weak signal.",
        },
    },
    "required": ["type", "strength", "value"],
}
_SIGNAL_REF_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": _REF_PROPERTIES,
    "required": ["type", "value"],
}

_PROPOSE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "label": {
            "type": "string",
            "description": "Rule label (e.g. 'Facturas'). A new label creates a new rule.",
        },
        "add": {
            "type": "array",
            "items": _SIGNAL_SCHEMA,
            "description": "Signals to add; prefer full phrases and exact addresses.",
        },
        "remove": {
            "type": "array",
            "items": _SIGNAL_REF_SCHEMA,
            "description": "Signals to remove.",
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


def _describe(signals: Iterable[Signal]) -> str:
    return ", ".join(f"{s.strength} {s.type} '{s.value}'" for s in signals)


def _problems(exc: ValidationError) -> str:
    """Without the rejected values: error results are logged."""
    return "; ".join(
        f"{'.'.join(str(part) for part in error['loc'])}: {error['msg']}"
        for error in exc.errors(include_input=False, include_context=False)
    )


def build_keyword_tools(
    service: KeywordRulesService, *, proposed_by: str
) -> list[SdkMcpTool[Any]]:
    @tool(
        "list_keyword_rules",
        "List the current keyword rules used to classify emails, in priority order.",
        {},
        annotations=ToolAnnotations(readOnlyHint=True),
    )
    async def list_keyword_rules(_args: dict[str, Any]) -> dict[str, Any]:
        lines = [
            f"- {rule.label} (priority {rule.priority}): {_describe(rule.signals)}"
            for rule in await service.list_rules()
        ]
        return _text("\n".join(lines) or "No rules defined.")

    @tool(
        "propose_keyword_change",
        "Propose adding/removing signals of an email classification rule. "
        "The change is NOT applied: it is stored as a proposal for the user to approve.",
        _PROPOSE_SCHEMA,
    )
    async def propose_keyword_change(args: dict[str, Any]) -> dict[str, Any]:
        try:
            change = KeywordChangeRequest.model_validate(args)
        except ValidationError as exc:
            return _text(f"Invalid proposal: {_problems(exc)}", is_error=True)

        proposal = service.propose(change, proposed_by=proposed_by)
        preview = await service.preview(proposal)
        return _text(
            f"Proposal {proposal.id} saved and pending user approval (not applied yet).\n"
            f"Rule '{proposal.label}': {len(proposal.add)} to add, "
            f"{len(proposal.remove)} to remove\n"
            f"Signals if approved: {_describe(preview) or '(group left empty and inactive)'}"
        )

    # Sender signals may be addresses of people: their values are never logged.
    return [
        logged_tool(list_keyword_rules, log_result=False),
        logged_tool(propose_keyword_change, log_args=False, log_result=False),
    ]


def build_keyword_tools_server(
    service: KeywordRulesService, *, proposed_by: str
) -> McpSdkServerConfig:
    return create_sdk_mcp_server(
        KEYWORD_TOOLS_SERVER,
        tools=build_keyword_tools(service, proposed_by=proposed_by),
    )
