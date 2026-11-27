"""Confirm/cancel gate and endpoint auth, tested without any LLM or network."""
import asyncio
import os

os.environ.update(
    GEMINI_API_KEY="x", HUBSPOT_ACCESS_TOKEN="x", MICROSOFT_APP_ID="x",
    MICROSOFT_APP_PASSWORD="x", MICROSOFT_APP_TENANT_ID="x",
    ALLOWED_USER_AAD_IDS="u1,u2", DATA_DIR="./data-test",
)

from app.audit import AuditHooks, AuditLog  # noqa: E402
from app.bot import HubSpotTeamsBot  # noqa: E402
from app.config import load_settings  # noqa: E402
from app.context import RunCtx  # noqa: E402
from app.memory import Store  # noqa: E402


def make_bot(tmp_path):
    s = load_settings()
    audit = AuditLog(tmp_path / "a.jsonl")
    store = Store(tmp_path / "t.db", 5)
    return HubSpotTeamsBot(s, team=None, store=store, audit=audit, adapter=None, hooks=AuditHooks(audit)), store


def ctx(user="u1"):
    return RunCtx(user_id=user, user_name="U", conversation_id="c1")


def test_confirm_without_pending(tmp_path):
    bot, _ = make_bot(tmp_path)
    assert "Nothing pending" in asyncio.run(bot._dispatch(ctx(), "CONFIRM"))


def test_cancel_clears_pending(tmp_path):
    bot, store = make_bot(tmp_path)
    store.set_pending("c1", "u1", "update deal 1")
    assert "Cancelled" in asyncio.run(bot._dispatch(ctx(), "cancel"))
    assert store.get_pending("c1", 600) is None


def test_other_user_cannot_confirm(tmp_path):
    bot, store = make_bot(tmp_path)
    store.set_pending("c1", "u1", "update deal 1")
    reply = asyncio.run(bot._dispatch(ctx("u2"), "confirm"))
    assert "Only the person" in reply
    assert store.get_pending("c1", 600) is not None  # still pending, untouched


def test_unauthenticated_request_rejected(tmp_path):
    from fastapi.testclient import TestClient

    from app import main

    class Dummy:  # stands in for the bot so we don't need the MCP server
        async def on_turn(self, ctx):
            raise AssertionError("must not run for unauthenticated requests")

    main.app.state.bot = Dummy()
    client = TestClient(main.app)  # no `with`: lifespan (MCP server) is not started
    r = client.post("/api/messages", json={"type": "message", "text": "hi", "serviceUrl": "http://x",
                                            "channelId": "msteams", "conversation": {"id": "1"},
                                            "from": {"id": "a"}, "recipient": {"id": "b"}})
    assert r.status_code in (401, 403)
    assert client.get("/health").json() == {"status": "ok"}
