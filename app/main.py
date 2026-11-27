"""FastAPI entrypoint. Run locally with:  uvicorn app.main:app --port 8000"""
from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager

# Datadog must start BEFORE `agents` / `openai` are imported below, so keep these two lines first.
from .config import load_settings  # also loads .env  # isort: skip
from .telemetry import init_datadog  # isort: skip

DATADOG_ON = init_datadog()

from agents.mcp import MCPServerStdio  # noqa: E402
from botbuilder.integration.aiohttp import CloudAdapter, ConfigurationBotFrameworkAuthentication  # noqa: E402
from botbuilder.schema import Activity  # noqa: E402
from fastapi import FastAPI, Request, Response  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402

from .audit import AuditHooks, AuditLog  # noqa: E402
from .bot import HubSpotTeamsBot  # noqa: E402
from .crm_agents import build_team  # noqa: E402
from .guardrails import make_tool_guardrails  # noqa: E402
from .llm import build_model  # noqa: E402
from .memory import Store  # noqa: E402
from .policy import hubspot_tool_filter  # noqa: E402

settings = load_settings()
logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"))
log = logging.getLogger("app")
audit = AuditLog(settings.audit_path)


class BotConfig:  # field names are what botbuilder's ConfigurationBotFrameworkAuthentication expects
    APP_ID = settings.app_id
    APP_PASSWORD = settings.app_password
    APP_TYPE = "SingleTenant"  # matches "Single Tenant" chosen when creating the Azure Bot
    APP_TENANTID = settings.app_tenant_id


adapter = CloudAdapter(ConfigurationBotFrameworkAuthentication(BotConfig()))


async def on_turn_error(context, error: Exception):
    audit.event("turn_error", None, error_type=type(error).__name__, error=str(error))


adapter.on_turn_error = on_turn_error


@asynccontextmanager
async def lifespan(app: FastAPI):
    # HubSpot MCP server as a child process. It gets ONLY what it needs: not our other secrets.
    server = MCPServerStdio(
        name="HubSpot MCP",
        params={
            "command": "npx",
            "args": ["-y", settings.hubspot_mcp_package],
            "env": {
                "PATH": os.environ.get("PATH", ""),
                "HOME": os.environ.get("HOME", "/tmp"),
                "PRIVATE_APP_ACCESS_TOKEN": settings.hubspot_token,
            },
        },
        cache_tools_list=True,
        client_session_timeout_seconds=30,
        tool_filter=hubspot_tool_filter,
        tool_input_guardrails=make_tool_guardrails(settings.max_batch_write),
    )
    store = Store(settings.db_path, settings.history_limit)
    model = build_model(settings, tracing=DATADOG_ON)
    hooks = AuditHooks(audit)
    async with server:
        team = build_team(settings, model, server, store, hooks)
        app.state.bot = HubSpotTeamsBot(settings, team, store, audit, adapter, hooks)
        audit.event("startup", None, model=settings.gemini_model, mcp=settings.hubspot_mcp_package, datadog=DATADOG_ON)
        yield
    audit.event("shutdown", None)


app = FastAPI(title="HubSpot Teams Bot", lifespan=lifespan)


@app.post("/api/messages")
async def messages(req: Request):
    if "application/json" not in req.headers.get("Content-Type", ""):
        return Response(status_code=415)
    activity = Activity().deserialize(await req.json())
    auth_header = req.headers.get("Authorization", "")
    try:
        invoke = await adapter.process_activity(auth_header, activity, req.app.state.bot.on_turn)
    except PermissionError:
        audit.event("request_rejected", None, reason="bad_auth")
        return Response(status_code=401)
    except Exception:
        log.exception("process_activity failed")
        return Response(status_code=500)
    if invoke:
        return JSONResponse(status_code=invoke.status, content=invoke.body)
    return Response(status_code=201)


@app.get("/health")
async def health():
    return {"status": "ok"}
