"""Teams message handling: access control, rate limiting, commands, confirm-before-write, audit."""
from __future__ import annotations

import asyncio
import time
from collections import OrderedDict, deque

from agents import (
    InputGuardrailTripwireTriggered,
    MaxTurnsExceeded,
    OutputGuardrailTripwireTriggered,
    RunConfig,
    Runner,
)
from botbuilder.core import ActivityHandler, TurnContext
from botbuilder.integration.aiohttp import CloudAdapter
from botbuilder.schema import Activity, ActivityTypes, ConversationReference

from .audit import AuditHooks, AuditLog
from .config import Settings
from .context import RunCtx
from .crm_agents import Team
from .memory import Store

HELP = (
    "I'm your HubSpot assistant. Try:\n"
    "- *Find contact Alex Rivera*\n"
    "- *Show open deals for Acme*\n"
    "- *Log a note on Acme's deal: sent pricing*\n\n"
    "Changes are never applied immediately: I'll propose them and you reply **CONFIRM** or **CANCEL**.\n"
    "Say *remember …* to save a preference, or *forget my notes* to clear them."
)
MAX_REPLY_CHARS = 6000


class HubSpotTeamsBot(ActivityHandler):
    def __init__(
        self,
        settings: Settings,
        team: Team,
        store: Store,
        audit: AuditLog,
        adapter: CloudAdapter,
        hooks: AuditHooks,
    ):
        self.s, self.team, self.store, self.audit, self.adapter = settings, team, store, audit, adapter
        self.hooks = hooks
        self._locks: dict[str, asyncio.Lock] = {}
        self._rate: dict[str, deque[float]] = {}
        self._seen: OrderedDict[str, None] = OrderedDict()  # dedupe Teams retries
        self._tasks: set[asyncio.Task] = set()

    # ── Teams entry points ──────────────────────────────────────────────────
    async def on_members_added_activity(self, members_added, turn_context: TurnContext):
        for m in members_added:
            if m.id != turn_context.activity.recipient.id:
                await turn_context.send_activity(HELP)

    async def on_message_activity(self, turn_context: TurnContext):
        activity = turn_context.activity
        text = (TurnContext.remove_recipient_mention(activity) or activity.text or "").strip()
        sender = activity.from_property
        user_id = (getattr(sender, "aad_object_id", None) or sender.id or "unknown")
        ctx = RunCtx(user_id=user_id, user_name=sender.name or "there", conversation_id=activity.conversation.id)

        # 1. Teams retries slow requests; ignore duplicates.
        if activity.id:
            if activity.id in self._seen:
                return
            self._seen[activity.id] = None
            while len(self._seen) > 500:
                self._seen.popitem(last=False)

        # 2. Tenant + allow-list check.
        tenant = getattr(activity.conversation, "tenant_id", None) or (activity.channel_data or {}).get(
            "tenant", {}
        ).get("id")
        if tenant and self.s.app_tenant_id and tenant.lower() != self.s.app_tenant_id.lower():
            self.audit.event("denied", ctx, reason="wrong_tenant", tenant=tenant)
            return
        if self.s.allowed_users and user_id.lower() not in self.s.allowed_users:
            self.audit.event("denied", ctx, reason="not_allowlisted")
            await turn_context.send_activity("Sorry, you're not authorized to use this bot.")
            return

        # 3. Rate limit.
        now = time.monotonic()
        window = self._rate.setdefault(user_id, deque())
        while window and now - window[0] > 60:
            window.popleft()
        if len(window) >= self.s.rate_limit_per_minute:
            self.audit.event("rate_limited", ctx)
            await turn_context.send_activity("Too many requests. Please wait a minute.")
            return
        window.append(now)

        # 4. Acknowledge now; do the slow LLM work in the background so Teams doesn't time out.
        await turn_context.send_activity(Activity(type=ActivityTypes.typing))
        ref = TurnContext.get_conversation_reference(activity)
        task = asyncio.create_task(self._process(ref, ctx, text))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _run_config(self, ctx: RunCtx, workflow: str) -> RunConfig:
        """Labels each Datadog trace: group by Teams conversation, and link back to the audit log via run_id."""
        return RunConfig(
            workflow_name=workflow,
            group_id=ctx.conversation_id,
            trace_metadata={"run_id": ctx.run_id},
        )

    # ── Background processing ───────────────────────────────────────────────
    async def _reply(self, ref: ConversationReference, text: str) -> None:
        text = text if len(text) <= MAX_REPLY_CHARS else text[:MAX_REPLY_CHARS] + "\n…(truncated)"

        async def send(tc: TurnContext):
            await tc.send_activity(text)

        await self.adapter.continue_conversation(ref, send, self.s.app_id)

    async def _process(self, ref: ConversationReference, ctx: RunCtx, text: str) -> None:
        lock = self._locks.setdefault(ctx.conversation_id, asyncio.Lock())
        async with lock:  # one run at a time per conversation (keeps session + pending state consistent)
            try:
                reply = await self._dispatch(ctx, text)
            except Exception as exc:  # last-resort net; details go to audit, not to the user
                self.audit.event("error", ctx, error_type=type(exc).__name__, error=str(exc))
                reply = f"Something went wrong (ref {ctx.run_id}). Please try again."
            try:
                await self._reply(ref, reply)
            except Exception as exc:
                self.audit.event("send_failed", ctx, error_type=type(exc).__name__, error=str(exc))

    async def _dispatch(self, ctx: RunCtx, text: str) -> str:
        cmd = text.lower().strip(" .!")
        self.audit.event("message", ctx, text=text)
        if cmd in {"help", "/help"}:
            return HELP
        if cmd in {"cancel", "/cancel"}:
            pending = self.store.get_pending(ctx.conversation_id, self.s.pending_ttl_seconds)
            self.store.clear_pending(ctx.conversation_id)
            self.audit.event("proposal_cancelled", ctx, had_pending=bool(pending))
            return "Cancelled. Nothing was changed." if pending else "Nothing pending."
        if cmd in {"confirm", "/confirm"}:
            return await self._confirm(ctx)

        # Any other message discards an unconfirmed proposal, so CONFIRM can't apply something stale.
        if self.store.get_pending(ctx.conversation_id, self.s.pending_ttl_seconds):
            self.store.clear_pending(ctx.conversation_id)
            self.audit.event("proposal_discarded", ctx)
        return await self._chat(ctx, text)

    async def _chat(self, ctx: RunCtx, text: str) -> str:
        try:
            result = await asyncio.wait_for(
                Runner.run(
                    self.team.orchestrator,
                    text,
                    context=ctx,
                    session=self.store.session(ctx.conversation_id),
                    hooks=self.hooks,
                    max_turns=self.s.max_turns,
                    run_config=self._run_config(ctx, "teams-chat"),
                ),
                timeout=self.s.run_timeout_seconds,
            )
        except InputGuardrailTripwireTriggered as exc:
            reason = (exc.guardrail_result.output.output_info or {}).get("reason")
            self.audit.event("guardrail_blocked_input", ctx, reason=reason)
            return f"I can't process that: {reason}"
        except OutputGuardrailTripwireTriggered:
            self.audit.event("guardrail_blocked_output", ctx)
            return "I blocked my own answer because it contained something that looked like a credential."
        except MaxTurnsExceeded:
            self.audit.event("max_turns_exceeded", ctx)
            return "That took too many steps. Try a narrower request."
        except asyncio.TimeoutError:
            self.audit.event("timeout", ctx)
            return "That took too long. Try a narrower request."

        reply = str(result.final_output or "(no answer)")
        if ctx.new_proposal:
            self.audit.event("proposal_created", ctx, summary=ctx.new_proposal)
            reply += (
                f"\n\n**Proposed change (not applied yet):**\n{ctx.new_proposal}\n\n"
                f"Reply **CONFIRM** to apply (expires in {self.s.pending_ttl_seconds // 60} min) or **CANCEL**."
            )
        return reply

    async def _confirm(self, ctx: RunCtx) -> str:
        pending = self.store.get_pending(ctx.conversation_id, self.s.pending_ttl_seconds)
        if not pending:
            return "Nothing pending (proposals expire after a few minutes). Ask me again."
        proposer, summary = pending

        approvers = self.s.write_approvers or self.s.allowed_users
        if ctx.user_id != proposer or (approvers and ctx.user_id.lower() not in approvers):
            self.audit.event("confirm_denied", ctx, proposer=proposer)
            return "Only the person who requested this change (and an approved user) can confirm it."

        # Clear BEFORE executing so a double-click can never apply the change twice.
        self.store.clear_pending(ctx.conversation_id)
        ctx.write_approved = True
        self.audit.event("write_approved", ctx, summary=summary)
        try:
            result = await asyncio.wait_for(
                Runner.run(
                    self.team.writer,
                    f"Apply exactly this user-confirmed change and nothing else:\n{summary}",
                    context=ctx,
                    session=self.store.session(ctx.conversation_id),
                    hooks=self.hooks,
                    max_turns=self.s.max_turns,
                    run_config=self._run_config(ctx, "crm-write"),
                ),
                timeout=self.s.run_timeout_seconds,
            )
        except (OutputGuardrailTripwireTriggered, MaxTurnsExceeded, asyncio.TimeoutError) as exc:
            self.audit.event("write_failed", ctx, error_type=type(exc).__name__)
            return "The change did not complete cleanly. Check HubSpot before retrying."
        self.audit.event("write_finished", ctx)
        return str(result.final_output or "Done.")
