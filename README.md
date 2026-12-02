# HubSpot × Teams multi-agent bot (Gemini + OpenAI Agents SDK)
[![M8ven Score](https://m8ven.ai/badge/mcp/vishalsikarwar20-hubspot-teams-agents-wgpcwy?v=0cd7ae030ef07aac093640e8b463478e)](https://m8ven.ai/mcp/vishalsikarwar20-hubspot-teams-agents-wgpcwy?s=readme)

📸 [**Working demo with screenshots**](docs/DEMONSTRATION.md) — HubSpot, agent traces, Teams Web Chat, Datadog.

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

## Why this matters

This project brings HubSpot CRM work into Microsoft Teams. Instead of switching apps or purchasing HubSpot
Breeze Agent or Microsoft Copilot for this workflow, your team can ask questions in Teams and have the bot
look up CRM records or prepare supported changes using natural language. Once you review and reply `CONFIRM`,
it can create or update records and log notes or tasks in HubSpot.

The multi-agent design separates responsibilities: the assistant that talks with you cannot write to the CRM,
the reader has read-only access, and a separate writer receives write access only to apply a confirmed proposal.
This keeps the workflow auditable and gives users a chance to review changes before they are made.

This is not unrestricted access to every HubSpot operation: deletion and property/schema changes are not
available, and writes are limited to the operations exposed by the HubSpot MCP tools. You still need HubSpot
API access and pay for the model and hosting you choose; the project avoids requiring Breeze Agent or Copilot
licenses, not all service costs.

## Files

| File                            | Purpose                                                                      |
| ------------------------------- | ---------------------------------------------------------------------------- |
| `app/main.py`                   | FastAPI app, Bot Framework adapter, starts the HubSpot MCP server            |
| `app/bot.py`                    | Teams handler: allow-list, rate limit, CONFIRM/CANCEL, background processing |
| `app/crm_agents.py`             | The three agents and orchestrator tools                                      |
| `app/policy.py`                 | **Which HubSpot tool each agent may call** (the main safety boundary)        |
| `app/guardrails.py`             | Input / output / tool-call guardrails                                        |
| `app/memory.py`                 | Session history, per-user notes, pending proposals (SQLite)                  |
| `app/audit.py`                  | Hash-chained JSONL audit log (file + stdout) and SDK hooks                   |
| `app/llm.py`                    | Gemini via OpenAI-compatible endpoint                                        |
| `scripts/make_teams_package.py` | Builds `dist/hubspot-bot.zip` (manifest + icons)                             |
| `tests/`                        | Offline tests (`pytest -q`)                                                  |

## 1. Run locally

```bash
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                  # then fill in the values marked SET
uvicorn app.main:app --port 8000
```

Needs Node.js (for `npx`). To test with Teams while running locally, expose port 8000 with a dev tunnel or
ngrok and set the Azure Bot messaging endpoint to `https://<tunnel>/api/messages`.

## 2. Azure Bot (portal)

1. Create **Azure Bot**: type **Single Tenant**, create new Microsoft App ID.
2. Settings → Configuration: copy **App ID** and **Tenant ID** into `.env`; _Manage Password_ → new client secret → copy the **Value** into `MICROSOFT_APP_PASSWORD`.
3. Channels → enable **Microsoft Teams**.
4. Messaging endpoint = `https://<your-host>/api/messages`.

## 3. Deploy to Azure Container Apps

```bash
az login
az extension add --name containerapp --upgrade
az group create -n rg-hubspot-bot -l <ALLOWED_REGION>

# Builds the Dockerfile in the cloud (this creates an Azure Container Registry, which is NOT free)
az containerapp up -n hubspot-bot-backend -g rg-hubspot-bot -l <ALLOWED_REGION> \
  --source . --target-port 8000 --ingress external

az containerapp secret set -n hubspot-bot-backend -g rg-hubspot-bot --secrets \
  gemini-key="<GEMINI_API_KEY>" hubspot-token="<HUBSPOT_ACCESS_TOKEN>" bot-secret="<CLIENT_SECRET_VALUE>"

az containerapp update -n hubspot-bot-backend -g rg-hubspot-bot --min-replicas 1 --max-replicas 1 \
  --set-env-vars GEMINI_API_KEY=secretref:gemini-key HUBSPOT_ACCESS_TOKEN=secretref:hubspot-token \
  MICROSOFT_APP_PASSWORD=secretref:bot-secret MICROSOFT_APP_ID="<APP_ID>" MICROSOFT_APP_TENANT_ID="<TENANT_ID>" \
  GEMINI_MODEL=gemini-2.5-flash ALLOWED_USER_AAD_IDS="<your-entra-object-id>"
```

Use `--min-replicas 1`: with scale-to-zero the first Teams message hits a cold start while Node spawns the MCP server.
Keep `max-replicas 1` too: sessions, notes and pending proposals live in a local SQLite file.

## 4. Teams

```bash
python scripts/make_teams_package.py      # → dist/hubspot-bot.zip
```

Teams → Apps → Manage your apps → Upload a custom app. **This only works if your tenant allows custom app upload.**
A university/work tenant often doesn't; use a Microsoft 365 developer tenant (or ask the tenant admin).

## Datadog observability (optional)

```powershell
pip install -r requirements-datadog.txt
```

In `.env` set `DD_LLMOBS_ENABLED=1`, `DD_API_KEY`, and `DD_SITE` (the domain you log in to). Restart the bot;
the startup line in the console should show `"datadog": true`. Send a message, then open
Datadog → **LLM Observability → Traces**: you should see `teams-chat` traces with agent / tool / LLM spans, plus
**input / output / total token counts** and latency on each LLM span. Traces are grouped per Teams conversation, and
each trace carries a `run_id` that matches the `run_id` in `data/audit.jsonl`.

- **Content is redacted by default** (`DD_CAPTURE_CONTENT=0`): prompts and tool output contain CRM records.
- In Azure, store `DD_API_KEY` as a Container Apps secret (`secretref:`), like the other keys.
- Seen in local tests with a fake Gemini-style server: token counts arrive, but the provider shows as "unknown",
  so cost estimates may not appear. Not verified against a real Datadog account.
- Datadog's own failures never break the bot; if nothing shows up, check `DD_SITE` and `DD_API_KEY` first.

## Safety model (what actually protects HubSpot)

- Orchestrator has **no** CRM tools. Reader gets read tools only. Writer gets write tools **only in the turn after the user replied CONFIRM** (`policy.py` filter + `guardrails.py` second check).
- Proposals are stored server-side; CONFIRM applies exactly what was shown, once, within 10 min, and only for the requester.
- Never exposed: property/schema changes. No delete tool exists in this MCP package version.
- Batch writes capped at `MAX_BATCH_WRITE`. Credentials/injection phrases blocked on input; credentials blocked on output.
- Audit log (`data/audit.jsonl`, also stdout → Log Analytics): messages, guardrail trips, every tool call + arguments, approvals. CRM _results_ are not logged. Each line includes a hash chain; it detects edits but is not a substitute for write-once storage.
- Prompt-injection regexes are a speed bump. The tool allow-lists are the real control.
- **Use read-only HubSpot scopes first.** Add write scopes only when testing the confirm flow.

## Known limits

- `lookup_crm` / HubSpot tool argument shapes come from `@hubspot/mcp-server@0.4.0` (beta). Re-check `policy.py` if you upgrade.
- Gemini's OpenAI-compatible endpoint is less battle-tested with the Agents SDK than OpenAI models. If tool calling misbehaves, try a different `GEMINI_MODEL` first.
- Chat history is capped at `HISTORY_LIMIT` items; long threads forget old context by design.
