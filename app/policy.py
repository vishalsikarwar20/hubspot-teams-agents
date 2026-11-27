"""Which HubSpot MCP tools each agent may use. This is the main safety boundary.

Tool names come from @hubspot/mcp-server 0.4.0. If you upgrade the package, re-check the names
(unknown tools are DENIED by default, so a new tool just won't show up until you add it here).
"""
from __future__ import annotations

from typing import Any

from agents.mcp import ToolFilterContext

READER_NAME = "CRM Reader"
WRITER_NAME = "CRM Writer"

READ_TOOLS = frozenset(
    {
        "hubspot-get-user-details",
        "hubspot-search-objects",
        "hubspot-list-objects",
        "hubspot-batch-read-objects",
        "hubspot-list-properties",
        "hubspot-get-property",
        "hubspot-get-schemas",
        "hubspot-list-associations",
        "hubspot-get-association-definitions",
        "hubspot-get-engagement",
        "hubspot-list-workflows",
        "hubspot-get-workflow",
        "hubspot-get-link",
    }
)

# Only usable by the Writer, and only during a turn the user explicitly confirmed.
WRITE_TOOLS = frozenset(
    {
        "hubspot-batch-create-objects",
        "hubspot-batch-update-objects",
        "hubspot-batch-create-associations",
        "hubspot-create-engagement",  # notes, tasks, calls...
        "hubspot-update-engagement",
    }
)

# Never exposed to any agent: schema changes and the feedback-link tool.
BLOCKED_TOOLS = frozenset(
    {"hubspot-create-property", "hubspot-update-property", "hubspot-generate-feedback-link"}
)

# Tools whose arguments contain a list under "inputs" (used for the batch-size cap).
BATCH_TOOLS = frozenset({"hubspot-batch-create-objects", "hubspot-batch-update-objects"})


def hubspot_tool_filter(ctx: ToolFilterContext, tool: Any) -> bool:
    name = tool.name
    if name in BLOCKED_TOOLS:
        return False
    if ctx.agent.name == READER_NAME:
        return name in READ_TOOLS
    if ctx.agent.name == WRITER_NAME:
        if name in READ_TOOLS:
            return True
        return name in WRITE_TOOLS and bool(getattr(ctx.run_context.context, "write_approved", False))
    return False  # orchestrator and anything else: no direct CRM access
