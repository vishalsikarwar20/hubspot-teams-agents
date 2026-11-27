# Working demo: end-to-end walkthrough

This records one real run of the bot against a HubSpot developer test account, an Azure Bot
Web Chat session, and the two observability backends wired into the project (OpenAI Agents SDK
traces and Datadog LLM Observability / APM). It's evidence the pieces described in
[`README.md`](../README.md) work together, not just a diagram.

Test query used throughout: **"give me all contact details in CRM"**.

## 1. Architecture

```
Teams ─▶ Azure Bot ─▶ POST /api/messages (FastAPI, Azure Container Apps)
                          │  access control · rate limit · dedupe · audit
                          ▼
              Orchestrator agent (no CRM access)
               ├─ lookup_crm ──▶ CRM Reader agent ──▶ HubSpot MCP (read tools only)
               ├─ prepare_change ─▶ stores proposal ─▶ user replies CONFIRM
               │                        └─▶ CRM Writer agent ──▶ HubSpot MCP (write tools, this turn only)
               └─ remember / forget_notes (long-term per-user notes)
```
![Architecture overview](screenshots/16-architecture-overview.png)

## 2. HubSpot side: a scoped service key, not a personal token

A **service key** (`app/config.py` reads it as `HUBSPOT_ACCESS_TOKEN`) was created for this
integration specifically, under HubSpot's Development → Keys → Service Keys, rather than reusing
a personal access key. Scoping the credential to the integration is what makes `policy.py`'s
tool allow-list meaningful — the key only grants what the key owner chose to grant in HubSpot.

![HubSpot service key](screenshots/01-hubspot-service-key.png)

HubSpot's own API Call Usage log confirms the calls actually reaching the CRM for this query:
`POST /crm-search-public/v3/contacts/search` plus companies/owners lookups — all `200`, all
reads. No write endpoint appears, which is consistent with the orchestrator having no write
tools until a user sends `CONFIRM` (`app/policy.py`, `app/guardrails.py::write_requires_approval`).

![HubSpot API call log](screenshots/02-hubspot-api-call-logs.png)

## 3. Agent execution trace (OpenAI Agents SDK)

The Agents SDK's own tracing dashboard shows the multi-agent structure from `app/crm_agents.py`
as it actually executed: the orchestrator (**HubSpot Assistant**) ran its `user_input_guardrail`,
then called its `lookup_crm` tool, which is `CRM Reader.as_tool(...)` — a nested agent, not a
direct HubSpot call. Each `Generation` node is one Gemini call (via
`app/llm.py::build_model`, Chat Completions through Gemini's OpenAI-compatible endpoint).

![Trace tree: orchestrator → lookup_crm → CRM Reader](screenshots/03-agent-trace-overview.png)

The Generation span detail confirms the model in use and token accounting Datadog later
aggregates: `gemini-3.5-flash-lite`, 933 tokens for that call, temperature 0.20 — matching
`ModelSettings(temperature=0.1-0.2)` set per agent in `crm_agents.py`.

Expanding a span's **Input** shows the orchestrator's dynamically-built system prompt
(`orchestrator_instructions` in `crm_agents.py`) — the safety rules, the CONFIRM/CANCEL
instruction, and the user's saved notes block, injected as data:

![Trace input: orchestrator system prompt](screenshots/04-agent-trace-system-prompt.png)

A later span shows the model's actual function call — `lookup_crm` invoked with the user's
question as its argument, which is then what triggers the CRM Reader sub-agent and, in turn,
HubSpot's `hubspot-search-objects` tool:

![Trace: tool call arguments](screenshots/05-agent-trace-tool-call.png)

## 4. Azure Bot Web Chat

Before testing inside Teams, the same flow was exercised through Azure Bot's built-in **Test in
Web Chat**, which talks to the deployed `/api/messages` endpoint exactly like Teams would. The
bot greets with its help text (`HELP` in `app/bot.py`) and accepts the test query:

![Web Chat: help text + query sent](screenshots/06-teams-webchat-start.png)
![Web Chat: same conversation, menu collapsed](screenshots/07-teams-webchat-collapsed.png)

...and returns the CRM Reader's answer, listing the contacts the HubSpot test account actually
holds, with HubSpot record IDs attached (needed later if a write is proposed against one of
these records):

![Web Chat: contact list result](screenshots/08-teams-webchat-result.png)

## 5. Datadog LLM Observability / APM

With `DD_LLMOBS_ENABLED=1` (`app/telemetry.py`), the same run is independently visible in
Datadog as a standard APM service, `hubspot-teams-bot`, reporting healthy with its outbound
calls broken out — the Bot Framework conversation POST, and the OAuth token exchange with
Microsoft Entra ID that authenticates it:

![Datadog APM: service health + outbound requests](screenshots/09-datadog-apm-health.png)
![Datadog APM: traces list](screenshots/10-datadog-apm-traces.png)

The service map draws the same dependency graph Datadog inferred automatically — one node,
two downstream dependencies — and each node's hover panel gives per-dependency traffic share,
error rate and latency, letting a specific slow or failing dependency be isolated quickly:

![Service map](screenshots/11-datadog-service-map.png)
![Service map, traffic focus](screenshots/12-datadog-service-map-focus.png)
![Service map: webchat.botframework.com detail](screenshots/13-datadog-service-map-webchat-detail.png)
![Service map: Microsoft Entra auth detail](screenshots/14-datadog-service-map-auth-detail.png)

Per `telemetry.py`'s `_redact` span processor, these traces carry token counts, latency and
span structure but not prompt or tool content by default (`DD_CAPTURE_CONTENT=0`) — CRM data
doesn't leave the audit log (`data/audit.jsonl`) and this APM view, which is why the content
seen in section 3 above comes from the Agents SDK's own trace viewer rather than Datadog.

## 6. HubSpot test account context

For reference, this is the HubSpot developer test account ("Developer test account 1") the bot
was pointed at throughout — a sandbox, not a production portal:

![HubSpot test account dashboard](screenshots/15-hubspot-crm-dashboard.png)

## What this does and doesn't demonstrate

- **Confirmed working:** read path end-to-end — Teams/Web Chat → bot → orchestrator →
  CRM Reader → HubSpot MCP → Gemini → reply; the tool allow-list limiting the orchestrator and
  reader to read-only calls; Datadog and Agents-SDK tracing both receiving data from the same run.
- **Not pictured here:** the CONFIRM-gated write path (`CRM Writer`, `hubspot-batch-update-objects`
  etc.) and the Teams-client (as opposed to Web Chat) flow — upload and test those the same way
  once Teams custom-app upload is enabled for your tenant.
