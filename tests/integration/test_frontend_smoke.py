"""Frontend smoke test: starts the API (with the test-double model) on a free port,
seeds one completed run, and renders every Streamlit page with AppTest, failing on
any exception. Run with: python -m pytest tests/integration/test_frontend_smoke.py"""

from __future__ import annotations

import socket
import threading
import time

import httpx
import pytest

from tests.conftest import ROOT


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture()
def live_backend(env, monkeypatch):
    import uvicorn

    from app.api.deps import Services
    from app.core.llm.base import LLMClient
    from app.main import create_app
    from tests.fakes import HeuristicLLM

    app = create_app(Services(llm_factory=lambda: LLMClient(HeuristicLLM(), max_concurrency=4)))
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    url = f"http://127.0.0.1:{port}"
    for _ in range(100):
        try:
            httpx.get(url + "/health", timeout=1)
            break
        except httpx.HTTPError:
            time.sleep(0.1)
    monkeypatch.setenv("BACKEND_URL", url)
    tok = httpx.post(url + "/api/workspaces", json={"name": "ui"}).json()["token"]
    h = {"Authorization": f"Bearer {tok}"}
    files = [("files", (p.name, p.read_bytes())) for p in sorted((ROOT / "demos/procurement_assistant/documents").iterdir())]
    ids = [d["doc_id"] for d in httpx.post(url + "/api/documents/upload", files=files, headers=h, timeout=60).json()["documents"]]
    run_id = httpx.post(url + "/api/agents/create", json={"brief": (ROOT / "demos/procurement_assistant/brief.txt").read_text(), "document_ids": ids}, headers=h).json()["run_id"]
    for _ in range(600):
        r = httpx.get(url + f"/api/runs/{run_id}", headers=h).json()
        if r["status"] in ("completed", "failed") and not r["job_active"]:
            break
        time.sleep(0.2)
    assert r["status"] == "completed", r["error"]
    yield {"url": url, "token": tok, "run_id": run_id, "agent_id": r["agent_id"]}
    server.should_exit = True


PAGES = ["dashboard", "create_agent", "generation", "evaluation", "optimization", "report", "playground"]


@pytest.mark.parametrize("page", PAGES)
def test_page_renders(live_backend, page):
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(ROOT / "frontend" / "pages" / f"{page}.py"), default_timeout=30)
    at.session_state["token"] = live_backend["token"]
    at.session_state["run_id"] = live_backend["run_id"]
    at.run()
    assert not at.exception, [e.message for e in at.exception]
    if page == "report":
        assert any("Final pass rate" in m.value for m in at.markdown)
    if page == "playground":
        at.chat_input[0].set_value("How many units of PU-4002 are in stock?").run()
        assert not at.exception, [e.message for e in at.exception]
        assert any("PU-4002" in m.value for m in at.markdown)
