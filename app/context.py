"""Per-turn run context shared by agents, hooks, guardrails and tool filters."""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field


@dataclass
class RunCtx:
    user_id: str  # Entra object ID (aadObjectId) or Teams user id fallback
    user_name: str
    conversation_id: str
    run_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    # True ONLY while executing a change the user explicitly confirmed (see bot.py).
    write_approved: bool = False
    # Set by the `prepare_change` tool; bot.py shows it to the user verbatim.
    new_proposal: str | None = None
