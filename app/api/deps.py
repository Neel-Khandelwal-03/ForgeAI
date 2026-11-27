"""Shared API dependencies: services, authentication, background jobs, rate limits."""

from __future__ import annotations

import threading
import time
from collections import OrderedDict, defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from typing import Callable

from fastapi import Header, Request

from app.core.config import get_settings
from app.core.errors import Conflict, Forbidden, ForgeError
from app.core.llm.base import LLMClient
from app.core.llm.providers import build_client
from app.core.logging import get_logger
from app.pipeline.factory import Factory
from app.runner.runtime import AgentRuntime
from app.schemas.agent import AgentDefinition
from app.storage.repository import Repository

log = get_logger(__name__)


class Services:
    """Process-wide singletons. Tests replace ``llm_factory`` with a test double."""

    def __init__(self, llm_factory: Callable[[], LLMClient] | None = None):
        self.settings = get_settings()
        self.repo = Repository()
        self.llm_factory = llm_factory or (lambda: build_client(self.settings))
        self.factory = Factory(self.repo, settings=self.settings, llm_factory=self.llm_factory)
        self.jobs = JobRunner(self.settings.BACKGROUND_WORKERS)
        self._chat_llm: LLMClient | None = None
        self._runtimes: "OrderedDict[tuple[str, int], AgentRuntime]" = OrderedDict()
        self._rt_lock = threading.Lock()

    @property
    def chat_llm(self) -> LLMClient:
        if self._chat_llm is None:
            self._chat_llm = self.llm_factory()
        return self._chat_llm

    def runtime(self, definition: dict) -> AgentRuntime:
        d = AgentDefinition.model_validate(definition)
        key = (d.agent_id, d.version)
        with self._rt_lock:
            if key in self._runtimes:
                self._runtimes.move_to_end(key)
                return self._runtimes[key]
        rt = AgentRuntime(d, self.chat_llm, self.repo.store)
        with self._rt_lock:
            self._runtimes[key] = rt
            while len(self._runtimes) > 8:
                self._runtimes.popitem(last=False)
        return rt


class JobRunner:
    """Bounded background execution; one active job per run."""

    def __init__(self, workers: int):
        self.pool = ThreadPoolExecutor(max_workers=max(1, workers), thread_name_prefix="forge-job")
        self.active: set[str] = set()
        self.lock = threading.Lock()

    def submit(self, run_id: str, fn: Callable[[], object]) -> None:
        with self.lock:
            if run_id in self.active:
                raise Conflict(f"run {run_id} already has a stage in progress")
            self.active.add(run_id)

        def wrapped():
            try:
                fn()
            except ForgeError as exc:
                log.warning("job for %s ended with %s: %s", run_id, exc.code, exc.message)
            except Exception:  # already recorded on the run by Factory._guard
                log.exception("job for %s crashed", run_id)
            finally:
                with self.lock:
                    self.active.discard(run_id)

        self.pool.submit(wrapped)

    def is_active(self, run_id: str) -> bool:
        with self.lock:
            return run_id in self.active


def services(request: Request) -> Services:
    return request.app.state.services


def parse_token(authorization: str | None) -> tuple[str, str] | None:
    if not authorization or not authorization.lower().startswith("bearer "):
        return None
    token = authorization[7:].strip()
    if "." not in token:
        return None
    ws, secret = token.split(".", 1)
    return ws, secret


def optional_workspace(request: Request, authorization: str | None = Header(default=None)) -> str | None:
    parsed = parse_token(authorization)
    if not parsed:
        return None
    ws, secret = parsed
    if services(request).repo.authenticate(ws, secret):
        return ws
    raise Forbidden("invalid workspace token")


def require_workspace(request: Request, authorization: str | None = Header(default=None)) -> str:
    ws = optional_workspace(request, authorization)
    if not ws:
        raise Forbidden("this action needs a workspace token: create one with POST /api/workspaces")
    return ws


def require_run_owner(svc: Services, run_id: str, workspace_id: str) -> dict:
    run = svc.repo.get_run(run_id, workspace_id)
    if run["workspace_id"] != workspace_id:
        raise Forbidden("only the owner of a run can change it")
    return run


class RateLimiter:
    """Sliding-window limiter per client key (protects free-tier LLM quotas)."""

    def __init__(self, limit: int, window_s: float):
        self.limit, self.window = limit, window_s
        self.hits: dict[str, deque] = defaultdict(deque)
        self.lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        with self.lock:
            q = self.hits[key]
            while q and now - q[0] > self.window:
                q.popleft()
            if len(q) >= self.limit:
                return False
            q.append(now)
            if len(self.hits) > 10000:
                self.hits.clear()
            return True
