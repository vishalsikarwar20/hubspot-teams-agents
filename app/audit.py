"""Audit trail: append-only JSONL (file + stdout), hash-chained so edits are detectable.

Logs WHO did WHAT and WHEN: messages, guardrail trips, tool calls, write approvals, errors.
Tool results (CRM data / PII) are NOT logged, only their size.
In Azure Container Apps, stdout lands in Log Analytics automatically.
"""
from __future__ import annotations

import hashlib
import json
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from agents import RunHooks

from .guardrails import SECRET_RE

MAX_FIELD_CHARS = 500


def _clean(value: Any) -> Any:
    if isinstance(value, str):
        value = SECRET_RE.sub("[REDACTED]", value)
        return value if len(value) <= MAX_FIELD_CHARS else value[:MAX_FIELD_CHARS] + "…"
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    return value


class AuditLog:
    def __init__(self, path: Path):
        self._path = path
        self._lock = threading.Lock()
        self._prev_hash = self._last_hash(path)

    @staticmethod
    def _last_hash(path: Path) -> str:
        try:
            lines = path.read_text(encoding="utf-8").strip().splitlines()
            return json.loads(lines[-1]).get("hash", "") if lines else ""
        except Exception:
            return ""

    def event(self, event: str, ctx: Any = None, **fields: Any) -> None:
        record = {
            "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            "event": event,
            "run_id": getattr(ctx, "run_id", None),
            "user_id": getattr(ctx, "user_id", None),
            "conversation_id": getattr(ctx, "conversation_id", None),
            **_clean(fields),
        }
        payload = json.dumps(record, ensure_ascii=False, default=str, sort_keys=True)
        with self._lock:  # one lock for hash + write so the chain order matches file order
            record["hash"] = hashlib.sha256((self._prev_hash + payload).encode()).hexdigest()
            self._prev_hash = record["hash"]
            line = json.dumps(record, ensure_ascii=False, default=str)
            with self._path.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
            print(line, file=sys.stdout, flush=True)


class AuditHooks(RunHooks):
    """Records every agent step and tool call made by the SDK (orchestrator and nested agents)."""

    def __init__(self, audit: AuditLog):
        self.audit = audit

    @staticmethod
    def _ctx(context: Any) -> Any:
        return getattr(context, "context", None)

    async def on_agent_start(self, context, agent) -> None:
        self.audit.event("agent_start", self._ctx(context), agent=agent.name)

    async def on_agent_end(self, context, agent, output) -> None:
        self.audit.event("agent_end", self._ctx(context), agent=agent.name)

    async def on_tool_start(self, context, agent, tool) -> None:
        self.audit.event(
            "tool_start",
            self._ctx(context),
            agent=agent.name,
            tool=tool.name,
            args=getattr(context, "tool_arguments", None),
        )

    async def on_tool_end(self, context, agent, tool, result) -> None:
        self.audit.event(
            "tool_end", self._ctx(context), agent=agent.name, tool=tool.name, result_chars=len(str(result))
        )
