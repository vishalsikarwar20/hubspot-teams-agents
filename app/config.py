"""Central configuration. Everything comes from environment variables (.env locally)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


def _csv(name: str) -> frozenset[str]:
    return frozenset(x.strip().lower() for x in os.getenv(name, "").split(",") if x.strip())


def _int(name: str, default: int) -> int:
    return int(os.getenv(name, default))


@dataclass(frozen=True)
class Settings:
    # Gemini
    gemini_api_key: str
    gemini_model: str
    gemini_base_url: str
    # HubSpot
    hubspot_token: str
    hubspot_mcp_package: str
    # Azure Bot
    app_id: str
    app_password: str
    app_tenant_id: str
    # Access control
    allowed_users: frozenset[str]
    write_approvers: frozenset[str]
    # Limits
    max_input_chars: int
    max_turns: int
    rate_limit_per_minute: int
    history_limit: int
    max_batch_write: int
    pending_ttl_seconds: int
    run_timeout_seconds: int
    # Storage
    data_dir: Path

    @property
    def db_path(self) -> Path:
        return self.data_dir / "bot.db"

    @property
    def audit_path(self) -> Path:
        return self.data_dir / "audit.jsonl"


REQUIRED = [
    "GEMINI_API_KEY",
    "HUBSPOT_ACCESS_TOKEN",
    "MICROSOFT_APP_ID",
    "MICROSOFT_APP_PASSWORD",
    "MICROSOFT_APP_TENANT_ID",
]


def load_settings(validate: bool = True) -> Settings:
    if validate:
        missing = [k for k in REQUIRED if not os.getenv(k)]
        if missing:
            raise RuntimeError(f"Missing required env vars: {', '.join(missing)} (see .env.example)")

    data_dir = Path(os.getenv("DATA_DIR", "./data"))
    data_dir.mkdir(parents=True, exist_ok=True)

    return Settings(
        gemini_api_key=os.getenv("GEMINI_API_KEY", ""),
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"),
        gemini_base_url=os.getenv(
            "GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/"
        ),
        hubspot_token=os.getenv("HUBSPOT_ACCESS_TOKEN", ""),
        hubspot_mcp_package=os.getenv("HUBSPOT_MCP_PACKAGE", "@hubspot/mcp-server@0.4.0"),
        app_id=os.getenv("MICROSOFT_APP_ID", ""),
        app_password=os.getenv("MICROSOFT_APP_PASSWORD", ""),
        app_tenant_id=os.getenv("MICROSOFT_APP_TENANT_ID", ""),
        allowed_users=_csv("ALLOWED_USER_AAD_IDS"),
        write_approvers=_csv("WRITE_APPROVER_AAD_IDS"),
        max_input_chars=_int("MAX_INPUT_CHARS", 2000),
        max_turns=_int("MAX_TURNS", 8),
        rate_limit_per_minute=_int("RATE_LIMIT_PER_MINUTE", 10),
        history_limit=_int("HISTORY_LIMIT", 20),
        max_batch_write=_int("MAX_BATCH_WRITE", 5),
        pending_ttl_seconds=_int("PENDING_TTL_SECONDS", 600),
        run_timeout_seconds=_int("RUN_TIMEOUT_SECONDS", 90),
        data_dir=data_dir,
    )
