"""Gemini through the OpenAI Agents SDK (Chat Completions, OpenAI-compatible endpoint)."""
from __future__ import annotations

from agents import OpenAIChatCompletionsModel, set_tracing_disabled
from openai import AsyncOpenAI

from .config import Settings


def build_model(s: Settings, tracing: bool = False) -> OpenAIChatCompletionsModel:
    # tracing=True only when Datadog is active (telemetry.init_datadog). Datadog hooks into the SDK's
    # tracing to build the workflow → agent → tool tree; with tracing disabled you'd only get
    # disconnected LLM calls. When Datadog is off, keep it disabled (nothing to export to).
    set_tracing_disabled(not tracing)

    client = AsyncOpenAI(api_key=s.gemini_api_key, base_url=s.gemini_base_url)
    # Chat Completions (not Responses API) is what Gemini's compatibility layer supports.
    return OpenAIChatCompletionsModel(model=s.gemini_model, openai_client=client)
