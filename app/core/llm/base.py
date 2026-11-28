"""Provider-independent LLM interface.

Every factory stage receives an :class:`LLMClient` rather than a concrete
provider, so stages are unit-testable and the provider is chosen purely by
configuration. The client adds usage metering, an optional token budget and a
global concurrency limit on top of a raw :class:`LLMProvider`.
"""

from __future__ import annotations

import logging
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Literal

from app.core.errors import BudgetExceeded

_log = logging.getLogger("app.llm")
HEARTBEAT_S = 30.0

Role = Literal["system", "user", "assistant"]


@dataclass
class Message:
    role: Role
    content: str

    def as_dict(self) -> dict:
        return {"role": self.role, "content": self.content}


@dataclass
class LLMResult:
    text: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_s: float = 0.0

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


class LLMProvider(ABC):
    """A raw chat-completion backend (Ollama, OpenAI-compatible API, test double)."""

    name: str = "abstract"

    def __init__(self, model: str):
        self.model = model

    @abstractmethod
    def complete(
        self,
        messages: list[Message],
        *,
        temperature: float = 0.0,
        max_tokens: int | None = None,
        json_mode: bool = False,
        model: str | None = None,
    ) -> LLMResult: ...

    def healthcheck(self) -> dict:
        return {"provider": self.name, "model": self.model}


@dataclass
class UsageMeter:
    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_s: float = 0.0
    by_stage: dict[str, dict[str, float]] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def record(self, result: LLMResult, stage: str) -> None:
        with self._lock:
            self.calls += 1
            self.prompt_tokens += result.prompt_tokens
            self.completion_tokens += result.completion_tokens
            self.latency_s += result.latency_s
            s = self.by_stage.setdefault(stage, {"calls": 0, "tokens": 0, "latency_s": 0.0})
            s["calls"] += 1
            s["tokens"] += result.total_tokens
            s["latency_s"] = round(s["latency_s"] + result.latency_s, 3)

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "calls": self.calls,
                "prompt_tokens": self.prompt_tokens,
                "completion_tokens": self.completion_tokens,
                "total_tokens": self.total_tokens,
                "latency_s": round(self.latency_s, 2),
                "by_stage": {k: dict(v) for k, v in self.by_stage.items()},
            }


class LLMClient:
    """Metered, budgeted, concurrency-limited facade over a provider."""

    def __init__(
        self,
        provider: LLMProvider,
        *,
        judge_model: str | None = None,
        token_budget: int = 0,
        max_concurrency: int = 2,
        meter: UsageMeter | None = None,
    ):
        self.provider = provider
        self.judge_model = judge_model or provider.model
        self.token_budget = token_budget
        self.meter = meter or UsageMeter()
        self._sem = threading.Semaphore(max(1, max_concurrency))
        self.stage = "default"

    @property
    def model(self) -> str:
        return self.provider.model

    def budget_remaining(self) -> int | None:
        if not self.token_budget:
            return None
        return self.token_budget - self.meter.total_tokens

    def chat(
        self,
        messages: list[Message],
        *,
        temperature: float = 0.0,
        max_tokens: int | None = None,
        json_mode: bool = False,
        role: Literal["worker", "judge"] = "worker",
        stage: str | None = None,
    ) -> LLMResult:
        remaining = self.budget_remaining()
        if remaining is not None and remaining <= 0:
            raise BudgetExceeded(f"Token budget of {self.token_budget} exhausted")
        model = self.judge_model if role == "judge" else self.provider.model
        with self._sem:
            started = time.perf_counter()
            done = threading.Event()

            def heartbeat():  # make slow providers visible instead of looking like a hang
                while not done.wait(HEARTBEAT_S):
                    _log.warning("still waiting for %s (%s, stage %s): %.0fs so far", self.provider.name, model,
                                 stage or self.stage, time.perf_counter() - started)

            threading.Thread(target=heartbeat, daemon=True).start()
            try:
                result = self.provider.complete(
                    messages, temperature=temperature, max_tokens=max_tokens, json_mode=json_mode, model=model
                )
            finally:
                done.set()
            if not result.latency_s:
                result.latency_s = time.perf_counter() - started
        self.meter.record(result, stage or self.stage)
        return result

    def child(self) -> "LLMClient":
        """A client sharing the same provider, meter and budget (used per stage)."""
        c = LLMClient(self.provider, judge_model=self.judge_model, token_budget=self.token_budget, meter=self.meter)
        c._sem = self._sem
        return c
