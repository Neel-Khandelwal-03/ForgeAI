"""Config validation, LLM providers (retries, rate limits, failures), structured output."""

from __future__ import annotations

import httpx
import pytest
from pydantic import BaseModel

from app.core.errors import BudgetExceeded, LLMProviderError, StructuredOutputError
from app.core.llm.base import LLMClient, LLMProvider, LLMResult, Message
from app.core.llm.structured import extract_json, generate_structured


# ---- configuration ----------------------------------------------------------------------
def test_production_config_rejects_unsafe_settings(monkeypatch):
    from app.core.config import Settings

    with pytest.raises(ValueError) as e:
        Settings(APP_ENV="production", LLM_PROVIDER="ollama", OLLAMA_BASE_URL="http://localhost:11434", ALLOWED_ORIGINS="*",
                 STORAGE_BACKEND="local", DATABASE_URL="sqlite:///x.db", _env_file=None)
    msg = str(e.value)
    assert "ALLOWED_ORIGINS" in msg and "localhost Ollama" in msg and "SQLite" in msg and "STORAGE_BACKEND=local" in msg


def test_config_caps_iterations_at_three():
    from app.core.config import Settings

    assert Settings(MAX_OPT_ITERATIONS=10, _env_file=None).MAX_OPT_ITERATIONS == 3


def test_valid_production_config():
    from app.core.config import Settings

    s = Settings(APP_ENV="production", LLM_PROVIDER="openai_compat", LLM_API_KEY="k", ALLOWED_ORIGINS="https://x.streamlit.app",
                 STORAGE_BACKEND="supabase", SUPABASE_URL="https://p.supabase.co", SUPABASE_KEY="k",
                 DATABASE_URL="postgresql://u:p@h:5432/db", _env_file=None)
    assert s.allowed_origins == ["https://x.streamlit.app"]


# ---- JSON extraction ------------------------------------------------------------------------
@pytest.mark.parametrize("raw,expected", [
    ('{"a": 1}', {"a": 1}),
    ('Sure! ```json\n{"a": 1,}\n``` hope that helps', {"a": 1}),
    ('Here you go: {"a": {"b": [1, 2]}} and more text {"c": 3}', {"a": {"b": [1, 2]}}),
    ('{"a": True, "b": None}', {"a": True, "b": None}),
    ('{"items": [{"q": "x"}, {"q": "y"', {"items": [{"q": "x"}, {"q": "y"}]}),  # truncated output
    ('{"text": "braces } inside { strings"}', {"text": "braces } inside { strings"}),
])
def test_extract_json_variants(raw, expected):
    assert extract_json(raw) == expected


def test_extract_json_rejects_garbage():
    with pytest.raises(ValueError):
        extract_json("I cannot help with that.")


class _Scripted(LLMProvider):
    name = "scripted"

    def __init__(self, replies):
        super().__init__("m")
        self.replies = list(replies)
        self.seen: list[list[Message]] = []

    def complete(self, messages, **kw):
        self.seen.append(messages)
        return LLMResult(text=self.replies.pop(0), model="m", prompt_tokens=100, completion_tokens=50)


class _Out(BaseModel):
    name: str
    n: int


def test_structured_output_retries_with_error_feedback():
    prov = _Scripted(["not json at all", '{"name": "x", "n": "not-a-number"}', '{"name": "x", "n": 3}'])
    out = generate_structured(LLMClient(prov), system="s", user="u", schema=_Out, retries=2)
    assert out == _Out(name="x", n=3)
    assert "Problem:" in prov.seen[1][-1].content  # validation error fed back to the model


def test_structured_output_gives_up_after_retries():
    prov = _Scripted(["nope", "still nope", "never"])
    with pytest.raises(StructuredOutputError):
        generate_structured(LLMClient(prov), system="s", user="u", schema=_Out, retries=2)


def test_token_budget_enforced():
    prov = _Scripted(['{"name": "a", "n": 1}'] * 5)
    client = LLMClient(prov, token_budget=200)
    client.chat([Message("user", "x")])
    client.chat([Message("user", "x")])  # 300 tokens used now
    with pytest.raises(BudgetExceeded):
        client.chat([Message("user", "x")])
    assert client.meter.calls == 2


# ---- HTTP providers -----------------------------------------------------------------------------
def _openai_with(handler):
    from app.core.llm.providers import OpenAICompatProvider

    p = OpenAICompatProvider("model-x", "https://api.example/v1", "secret", max_retries=3)
    p._client = httpx.Client(transport=httpx.MockTransport(handler))
    return p


def test_openai_provider_retries_rate_limit_then_succeeds(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    calls = {"n": 0}

    def handler(req: httpx.Request):
        calls["n"] += 1
        assert req.headers["authorization"] == "Bearer secret"
        if calls["n"] < 3:
            return httpx.Response(429, headers={"retry-after": "1"}, json={"error": "rate"})
        return httpx.Response(200, json={"choices": [{"message": {"content": "hi"}}], "usage": {"prompt_tokens": 5, "completion_tokens": 2}})

    r = _openai_with(handler).complete([Message("user", "x")])
    assert r.text == "hi" and r.total_tokens == 7 and calls["n"] == 3


def test_openai_provider_non_retryable_error_is_sanitized(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    p = _openai_with(lambda req: httpx.Response(401, json={"error": "bad key secret-123"}))
    with pytest.raises(LLMProviderError) as e:
        p.complete([Message("user", "x")])
    assert "secret" not in e.value.message and "401" in e.value.message


def test_openai_provider_gives_up_on_outage(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)

    def handler(req):
        raise httpx.ConnectTimeout("timeout")

    with pytest.raises(LLMProviderError) as e:
        _openai_with(handler).complete([Message("user", "x")])
    assert "4 attempts" in e.value.message


def test_openai_provider_falls_back_when_json_mode_unsupported(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)

    def handler(req: httpx.Request):
        body = req.read().decode()
        if "response_format" in body:
            return httpx.Response(400, json={"error": "response_format not supported"})
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    assert _openai_with(handler).complete([Message("user", "x")], json_mode=True).text == "{}"


def test_ollama_provider_payload(monkeypatch):
    from app.core.llm.providers import OllamaProvider

    def handler(req: httpx.Request):
        import json

        body = json.loads(req.read())
        assert req.url.path == "/api/chat" and body["format"] == "json" and body["stream"] is False
        return httpx.Response(200, json={"message": {"content": "{\"ok\": true}"}, "prompt_eval_count": 3, "eval_count": 4})

    p = OllamaProvider("llama3.1:8b", "http://ollama:11434")
    p._client = httpx.Client(transport=httpx.MockTransport(handler))
    r = p.complete([Message("user", "x")], json_mode=True)
    assert r.total_tokens == 7


def test_reasoning_params_floor_and_fallback(monkeypatch):
    import json

    from app.core.llm.providers import OpenAICompatProvider

    monkeypatch.setattr("time.sleep", lambda s: None)
    seen = []

    def handler(req: httpx.Request):
        body = json.loads(req.read())
        seen.append(body)
        if "reasoning_effort" in body:
            return httpx.Response(400, json={"error": {"message": "reasoning_effort is not supported for this model"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

    p = OpenAICompatProvider("m", "https://api.example/v1", "k", reasoning_effort="low", min_completion_tokens=1024)
    p._client = httpx.Client(transport=httpx.MockTransport(handler))
    p.complete([Message("user", "x")], max_tokens=200)
    assert seen[0]["reasoning_effort"] == "low" and seen[0]["max_tokens"] == 1024
    assert "reasoning_effort" not in seen[1]
    p.complete([Message("user", "x")], max_tokens=4000)
    assert seen[-1]["max_tokens"] == 4000 and "reasoning_effort" not in seen[-1]


def test_provider_error_includes_reason(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    p = _openai_with(lambda req: httpx.Response(404, json={"error": {"message": "The model `llama-3.1-8b-instant` has been decommissioned"}}))
    with pytest.raises(LLMProviderError) as e:
        p.complete([Message("user", "x")])
    assert "decommissioned" in e.value.message and "404" in e.value.message


def test_slow_calls_emit_heartbeat(monkeypatch, caplog):
    import logging
    import time as _t

    import app.core.llm.base as base

    monkeypatch.setattr(base, "HEARTBEAT_S", 0.05)

    class Slow(LLMProvider):
        name = "slow"

        def complete(self, messages, **kw):
            _t.sleep(0.2)
            return LLMResult(text="{}", model="m")

    with caplog.at_level(logging.WARNING, logger="app.llm"):
        LLMClient(Slow("m")).chat([Message("user", "x")], stage="eval_generation")
    assert any("still waiting for slow" in r.message for r in caplog.records)


@pytest.mark.parametrize("gen,expected", [
    ('{"name": "csv_lookup", "arguments": {"query": "PU-4002"}}', {"tool": "csv_lookup", "args": {"query": "PU-4002"}}),
    ('<function=calculator>{"expression": "3 * 1640"}</function>', {"tool": "calculator", "args": {"expression": "3 * 1640"}}),
    ('csv_lookup{"filters": {"part_no": "ME-1001"}}', {"tool": "csv_lookup", "args": {"filters": {"part_no": "ME-1001"}}}),
    ('{"name": "functions.csv_lookup", "arguments": "{\\"query\\": \\"x\\"}"}', {"tool": "csv_lookup", "args": {"query": "x"}}),
])
def test_recover_groq_failed_generation(gen, expected):
    import json

    from app.core.llm.providers import recover_failed_generation

    body = json.dumps({"error": {"message": "Tool choice is none, but model called a tool", "code": "tool_use_failed", "failed_generation": gen}})
    assert json.loads(recover_failed_generation(body)) == expected


def test_provider_turns_tool_use_failed_into_tool_json(monkeypatch):
    import json

    monkeypatch.setattr("time.sleep", lambda s: None)
    body = {"error": {"message": "Tool choice is none, but model called a tool", "type": "invalid_request_error", "code": "tool_use_failed",
                      "failed_generation": '{"name": "csv_lookup", "arguments": {"query": "SF-8002"}}'}}
    p = _openai_with(lambda req: httpx.Response(400, json=body))
    r = p.complete([Message("user", "x")], json_mode=True)
    assert json.loads(r.text) == {"tool": "csv_lookup", "args": {"query": "SF-8002"}}
