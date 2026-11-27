"""Optional Datadog LLM Observability (tokens, latency, errors, agent/tool traces).

Off unless BOTH DD_LLMOBS_ENABLED=1 and DD_API_KEY are set (see .env.example).
Must run BEFORE `agents` / `openai` are imported (main.py does this first).

What reaches Datadog: span structure (workflow → agent → llm / tool), model name, token counts,
timings, errors. Prompt / tool *content* is REDACTED unless DD_CAPTURE_CONTENT=1, because
it contains CRM records (names, emails, deals).
"""
from __future__ import annotations

import logging
import os

log = logging.getLogger("telemetry")


def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "on"}


_PLACEHOLDER = "[redacted]"


def _blank(messages):
    # Replace content, keep roles. An EMPTY list would be treated by ddtrace as "unchanged" for
    # tool/agent/workflow spans (found by testing), so we must substitute a placeholder instead.
    return [{"content": _PLACEHOLDER, "role": (m.get("role") if isinstance(m, dict) else "") or ""} for m in messages]


def _redact(span):
    """Datadog span_processor: hide prompt/tool content; tokens, latency and structure are unaffected."""
    span.input = _blank(span.input or [])
    span.output = _blank(span.output or [])
    # Keep only run_id so a Datadog trace can be matched to data/audit.jsonl.
    span.metadata = {k: v for k, v in (span.metadata or {}).items() if k == "run_id"}
    return span


class _DropNoKeyWarning(logging.Filter):
    """The Agents SDK logs 'OPENAI_API_KEY is not set, skipping trace export' on every export."""

    def filter(self, record: logging.LogRecord) -> bool:
        return "skipping trace export" not in record.getMessage()


def init_datadog() -> bool:
    """Returns True if Datadog tracing is active."""
    if not _truthy(os.getenv("DD_LLMOBS_ENABLED")):
        return False
    api_key = os.getenv("DD_API_KEY", "").strip()
    if not api_key:
        log.warning("DD_LLMOBS_ENABLED is set but DD_API_KEY is empty: Datadog tracing stays OFF.")
        return False
    try:
        from ddtrace.llmobs import LLMObs
    except ImportError:
        log.warning("ddtrace is not installed (pip install -r requirements-datadog.txt): Datadog tracing stays OFF.")
        return False

    LLMObs.enable(
        ml_app=os.getenv("DD_LLMOBS_ML_APP", "hubspot-teams-bot"),
        api_key=api_key,
        site=os.getenv("DD_SITE", "datadoghq.com"),
        agentless_enabled=True,  # we don't run a Datadog Agent
        integrations_enabled=True,
        span_processor=None if _truthy(os.getenv("DD_CAPTURE_CONTENT")) else _redact,
    )
    # The SDK's own exporter would upload traces (incl. CRM data) to OpenAI if an OpenAI key existed.
    # We don't use OpenAI, so make sure it can never happen.
    os.environ.pop("OPENAI_API_KEY", None)
    logging.getLogger("openai.agents").addFilter(_DropNoKeyWarning())
    return True
