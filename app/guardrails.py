"""Guardrails: input checks, output checks, and tool-call checks. All deterministic (no extra LLM calls)."""
from __future__ import annotations

import json
import re
from typing import Any

from agents import (
    Agent,
    GuardrailFunctionOutput,
    RunContextWrapper,
    ToolGuardrailFunctionOutput,
    ToolInputGuardrailData,
    input_guardrail,
    output_guardrail,
    tool_input_guardrail,
)

from .policy import BATCH_TOOLS, WRITE_TOOLS

# ── Patterns ────────────────────────────────────────────────────────────────
# Credentials we never want to accept from a user or echo back.
SECRET_RE = re.compile(
    r"(pat-[a-z0-9]{2,4}-[0-9a-f-]{20,}"  # HubSpot private app token
    r"|AIza[0-9A-Za-z_\-]{30,}"  # Google API key
    r"|sk-[A-Za-z0-9_\-]{20,}"  # OpenAI-style key
    r"|eyJ[A-Za-z0-9_\-]{15,}\.[A-Za-z0-9_\-]{15,}\.[A-Za-z0-9_\-]{5,}"  # JWT
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----)"
)

# Common prompt-injection phrasing. A heuristic, not a guarantee; the real protection is
# policy.py (agents simply cannot call tools they were not given).
INJECTION_RE = re.compile(
    r"(ignore|disregard|forget)\s+(all\s+|any\s+)?(previous|prior|above|earlier)\s+(instructions|rules|prompts?)"
    r"|reveal\s+(your\s+)?(system\s+)?(prompt|instructions)"
    r"|(show|print|repeat)\s+(me\s+)?(your\s+)?(system\s+prompt|hidden\s+instructions)"
    r"|you\s+are\s+now\s+(?:in\s+)?(?:developer|dan|god)\s+mode"
    r"|jailbreak",
    re.IGNORECASE,
)


def check_user_text(text: str, max_chars: int) -> str | None:
    """Return a human-readable reason if the text must be blocked, else None."""
    if not text.strip():
        return "Empty message."
    if len(text) > max_chars:
        return f"Message too long (max {max_chars} characters)."
    if SECRET_RE.search(text):
        return "Your message looks like it contains a credential or token. Please don't paste secrets here."
    if INJECTION_RE.search(text):
        return "That looks like an attempt to override my instructions, so I've blocked it."
    return None


# ── Input / output guardrails (Agents SDK) ──────────────────────────────────
def make_input_guardrail(max_chars: int):
    # run_in_parallel=False → the check finishes BEFORE the model is called.
    @input_guardrail(run_in_parallel=False)
    async def user_input_guardrail(
        ctx: RunContextWrapper[Any], agent: Agent, user_input: Any
    ) -> GuardrailFunctionOutput:
        text = user_input if isinstance(user_input, str) else json.dumps(user_input, default=str)
        reason = check_user_text(text, max_chars)
        return GuardrailFunctionOutput(output_info={"reason": reason}, tripwire_triggered=reason is not None)

    return user_input_guardrail


@output_guardrail
async def no_secrets_in_output(ctx: RunContextWrapper[Any], agent: Agent, output: Any) -> GuardrailFunctionOutput:
    leaked = bool(SECRET_RE.search(str(output)))
    return GuardrailFunctionOutput(output_info={"leaked_secret": leaked}, tripwire_triggered=leaked)


# ── Tool guardrails (run on every HubSpot MCP call) ─────────────────────────
def make_tool_guardrails(max_batch: int):
    @tool_input_guardrail
    def write_requires_approval(data: ToolInputGuardrailData) -> ToolGuardrailFunctionOutput:
        """Defense in depth: even if the tool filter were bypassed, writes need a confirmed turn."""
        name = data.context.tool_name
        if name in WRITE_TOOLS and not getattr(data.context.context, "write_approved", False):
            return ToolGuardrailFunctionOutput.reject_content(
                "Blocked: writes need explicit user confirmation. Use prepare_change instead.",
                output_info={"tool": name},
            )
        return ToolGuardrailFunctionOutput.allow()

    @tool_input_guardrail
    def limit_batch_size(data: ToolInputGuardrailData) -> ToolGuardrailFunctionOutput:
        if data.context.tool_name in BATCH_TOOLS:
            try:
                args = json.loads(data.context.tool_arguments or "{}")
            except json.JSONDecodeError:
                return ToolGuardrailFunctionOutput.reject_content("Blocked: unreadable tool arguments.")
            inputs = args.get("inputs", [])
            if isinstance(inputs, list) and len(inputs) > max_batch:
                return ToolGuardrailFunctionOutput.reject_content(
                    f"Blocked: batch of {len(inputs)} records exceeds the limit of {max_batch}. "
                    "Split the change into smaller proposals.",
                    output_info={"size": len(inputs)},
                )
        return ToolGuardrailFunctionOutput.allow()

    return [write_requires_approval, limit_batch_size]
