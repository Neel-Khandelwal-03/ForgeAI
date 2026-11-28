"""Concrete LLM providers and the configuration-driven factory."""

from __future__ import annotations

import json
import re
import time

import httpx

from app.core.config import Settings, get_settings
from app.core.errors import LLMProviderError
from app.core.llm.base import LLMClient, LLMProvider, LLMResult, Message
from app.core.llm.http_base import post_with_retries


class OllamaProvider(LLMProvider):
    """Local development provider using Ollama's native ``/api/chat`` endpoint."""

    name = "ollama"

    def __init__(self, model: str, base_url: str, *, timeout_s: float = 120.0, max_retries: int = 3, num_ctx: int = 8192):
        super().__init__(model)
        self.base_url = base_url.rstrip("/")
        self.max_retries = max_retries
        self.num_ctx = num_ctx
        self._client = httpx.Client(timeout=httpx.Timeout(timeout_s, connect=10.0))

    def complete(self, messages, *, temperature=0.0, max_tokens=None, json_mode=False, model=None) -> LLMResult:
        payload: dict = {
            "model": model or self.model,
            "messages": [m.as_dict() for m in messages],
            "stream": False,
            "options": {"temperature": temperature, "num_ctx": self.num_ctx},
        }
        if max_tokens:
            payload["options"]["num_predict"] = max_tokens
        if json_mode:
            payload["format"] = "json"
        started = time.perf_counter()
        resp = post_with_retries(
            self._client, f"{self.base_url}/api/chat", json=payload, max_retries=self.max_retries, provider="Ollama"
        )
        data = resp.json()
        text = (data.get("message") or {}).get("content", "")
        return LLMResult(
            text=text,
            model=payload["model"],
            prompt_tokens=int(data.get("prompt_eval_count") or 0),
            completion_tokens=int(data.get("eval_count") or 0),
            latency_s=time.perf_counter() - started,
        )

    def healthcheck(self) -> dict:
        try:
            r = self._client.get(f"{self.base_url}/api/tags", timeout=5)
            models = [m.get("name") for m in r.json().get("models", [])]
            return {"provider": self.name, "model": self.model, "reachable": True, "model_available": self.model in models}
        except Exception:
            return {"provider": self.name, "model": self.model, "reachable": False}


class OpenAICompatProvider(LLMProvider):
    """Hosted inference through any OpenAI-compatible ``/chat/completions`` API
    (Groq, OpenRouter, Together, Hugging Face router, vLLM, LM Studio...)."""

    name = "openai_compat"

    def __init__(self, model: str, base_url: str, api_key: str, *, timeout_s: float = 120.0, max_retries: int = 4,
                 reasoning_effort: str = "", min_completion_tokens: int = 0):
        super().__init__(model)
        self.reasoning_effort = reasoning_effort.strip().lower()
        self.min_completion_tokens = max(0, min_completion_tokens)
        self.base_url = base_url.rstrip("/")
        self.max_retries = max_retries
        self._headers = {"Content-Type": "application/json"}
        if api_key:
            self._headers["Authorization"] = f"Bearer {api_key}"
        self._client = httpx.Client(timeout=httpx.Timeout(timeout_s, connect=10.0))
        self._json_mode_supported = True
        self._reasoning_supported = True

    def complete(self, messages, *, temperature=0.0, max_tokens=None, json_mode=False, model=None) -> LLMResult:
        payload: dict = {
            "model": model or self.model,
            "messages": [m.as_dict() for m in messages],
            "temperature": temperature,
        }
        if max_tokens or self.min_completion_tokens:
            payload["max_tokens"] = max(max_tokens or 0, self.min_completion_tokens)
        if json_mode and self._json_mode_supported:
            payload["response_format"] = {"type": "json_object"}
        if self.reasoning_effort and self._reasoning_supported:
            payload["reasoning_effort"] = self.reasoning_effort
        started = time.perf_counter()
        url = f"{self.base_url}/chat/completions"
        for _ in range(3):
            try:
                resp = post_with_retries(self._client, url, json=payload, headers=self._headers, max_retries=self.max_retries, provider="LLM API")
                break
            except LLMProviderError as exc:
                # Some servers/models reject optional parameters: drop them once and retry.
                body = str(exc.details.get("body", "")).lower() + exc.message.lower()
                if exc.details.get("status") == 400 and "response_format" in payload and ("response_format" in body or "json" in body):
                    self._json_mode_supported = False
                    payload.pop("response_format")
                elif exc.details.get("status") == 400 and "reasoning_effort" in payload and "reasoning" in body:
                    self._reasoning_supported = False
                    payload.pop("reasoning_effort")
                elif exc.details.get("status") == 400 and ("tool_use_failed" in body or "tool choice is none" in body):
                    # gpt-oss on Groq sometimes emits a *native* tool call although no tools were sent.
                    # Its attempted output is in error.failed_generation: translate it into the text
                    # protocol the runner understands ({"tool": ..., "args": ...}) instead of failing.
                    recovered = recover_failed_generation(str(exc.details.get("body", "")))
                    if recovered is None:
                        raise
                    return LLMResult(text=recovered, model=payload["model"], latency_s=time.perf_counter() - started)
                else:
                    raise
        else:  # pragma: no cover - defensive
            raise LLMProviderError("LLM API rejected the request")
        data = resp.json()
        try:
            text = data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise LLMProviderError("LLM API returned an unexpected response shape") from exc
        usage = data.get("usage") or {}
        return LLMResult(
            text=text,
            model=payload["model"],
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
            latency_s=time.perf_counter() - started,
        )


_FN_TAG = re.compile(r"<function=([\w\-.]+)>?\s*(\{.*\})", re.DOTALL)
_FN_BARE = re.compile(r"^\s*([\w\-.]+)\s*(\{.*\})", re.DOTALL)


def recover_failed_generation(body: str) -> str | None:
    """Turn Groq's ``failed_generation`` (a rejected native tool call, or plain text) into usable output."""
    try:
        err = json.loads(body).get("error", {})
    except (ValueError, AttributeError):
        return None
    gen = err.get("failed_generation") if isinstance(err, dict) else None
    if not isinstance(gen, str) or not gen.strip():
        return None
    gen = gen.strip().replace("</function>", "")
    name, args = None, None
    try:
        obj = json.loads(gen)
        if isinstance(obj, dict) and "name" in obj:
            name, args = obj.get("name"), obj.get("arguments") or obj.get("parameters") or {}
        elif isinstance(obj, dict):
            return gen  # already a JSON answer object
    except ValueError:
        m = _FN_TAG.search(gen) or _FN_BARE.match(gen)
        if m:
            name = m.group(1)
            try:
                args = json.loads(m.group(2))
            except ValueError:
                args = {}
    if name:
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                args = {}
        name = str(name).split(".")[-1]  # e.g. "functions.csv_lookup"
        return json.dumps({"tool": name, "args": args if isinstance(args, dict) else {}})
    return gen  # plain text the model produced; the caller parses or re-prompts


def build_provider(settings: Settings | None = None) -> LLMProvider:
    s = settings or get_settings()
    if s.LLM_PROVIDER == "ollama":
        return OllamaProvider(
            s.LLM_MODEL, s.OLLAMA_BASE_URL, timeout_s=s.LLM_TIMEOUT_S, max_retries=s.LLM_MAX_RETRIES, num_ctx=s.LLM_NUM_CTX
        )
    return OpenAICompatProvider(
        s.LLM_MODEL, s.LLM_BASE_URL, s.LLM_API_KEY, timeout_s=s.LLM_TIMEOUT_S, max_retries=s.LLM_MAX_RETRIES,
        reasoning_effort=s.LLM_REASONING_EFFORT, min_completion_tokens=s.LLM_MIN_COMPLETION_TOKENS,
    )


def build_client(settings: Settings | None = None, *, provider: LLMProvider | None = None) -> LLMClient:
    s = settings or get_settings()
    return LLMClient(
        provider or build_provider(s),
        judge_model=s.judge_model,
        token_budget=s.RUN_TOKEN_BUDGET,
        max_concurrency=s.LLM_MAX_CONCURRENCY,
    )


__all__ = ["OllamaProvider", "OpenAICompatProvider", "build_provider", "build_client", "Message"]
