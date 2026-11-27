"""Datadog toggle + redaction logic (no network)."""
import logging
from types import SimpleNamespace

from app import telemetry


def test_off_by_default(monkeypatch):
    monkeypatch.delenv("DD_LLMOBS_ENABLED", raising=False)
    assert telemetry.init_datadog() is False


def test_enabled_without_key_stays_off(monkeypatch):
    monkeypatch.setenv("DD_LLMOBS_ENABLED", "1")
    monkeypatch.setenv("DD_API_KEY", "  ")
    assert telemetry.init_datadog() is False


def test_redact_hides_content_keeps_run_id():
    span = SimpleNamespace(
        input=[{"content": "find alex@x.com", "role": "user", "tool_calls": [{"arguments": {"q": "alex@x.com"}}]}],
        output=[{"content": "Alex, deal Acme", "role": "assistant"}],
        metadata={"run_id": "abc123", "temperature": 0.1, "tool_config": {"secret": 1}},
    )
    out = telemetry._redact(span)
    blob = str(out.input) + str(out.output) + str(out.metadata)
    assert "alex@x.com" not in blob and "Acme" not in blob and "secret" not in blob
    assert out.input[0]["role"] == "user" and out.output[0]["role"] == "assistant"
    assert out.metadata == {"run_id": "abc123"}


def test_redact_handles_empty_span():
    span = SimpleNamespace(input=[], output=[], metadata=None)
    out = telemetry._redact(span)
    assert out.input == [] and out.output == [] and out.metadata == {}


def test_no_key_warning_is_filtered():
    f = telemetry._DropNoKeyWarning()
    noisy = logging.LogRecord("openai.agents", logging.WARNING, "", 0, "OPENAI_API_KEY is not set, skipping trace export", (), None)
    other = logging.LogRecord("openai.agents", logging.WARNING, "", 0, "something else", (), None)
    assert f.filter(noisy) is False and f.filter(other) is True
