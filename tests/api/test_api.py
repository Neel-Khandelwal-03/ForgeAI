from __future__ import annotations

import time

import pytest
from fastapi.testclient import TestClient

from tests.conftest import ROOT


@pytest.fixture()
def client(env):
    from app.api.deps import Services
    from app.core.llm.base import LLMClient
    from app.main import create_app
    from tests.fakes import HeuristicLLM

    svc = Services(llm_factory=lambda: LLMClient(HeuristicLLM(), max_concurrency=4))
    app = create_app(svc)
    with TestClient(app) as c:
        yield c


def _ws(client):
    r = client.post("/api/workspaces", json={"name": "t"})
    assert r.status_code == 201
    return {"Authorization": f"Bearer {r.json()['token']}"}


def _upload(client, headers, demo="hr_assistant"):
    files = [("files", (p.name, p.read_bytes())) for p in sorted((ROOT / "demos" / demo / "documents").iterdir())]
    r = client.post("/api/documents/upload", files=files, headers=headers)
    assert r.status_code == 201, r.text
    return [d["doc_id"] for d in r.json()["documents"]]


def _poll(client, run_id, headers, until=("completed", "failed", "awaiting_input", "awaiting_approval"), timeout=120):
    t0 = time.time()
    while time.time() - t0 < timeout:
        r = client.get(f"/api/runs/{run_id}", headers=headers).json()
        if r["status"] in until and not r["job_active"]:
            return r
        time.sleep(0.2)
    raise AssertionError("run did not finish")


def test_health(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_upload_validation(client):
    h = _ws(client)
    assert client.post("/api/documents/upload", files=[("files", ("a.pdf", b"hello"))]).status_code == 403  # no token
    r = client.post("/api/documents/upload", files=[("files", ("a.exe", b"MZ..."))], headers=h)
    assert r.status_code == 422 and r.json()["error"]["code"] == "document_error"
    r = client.post("/api/documents/upload", files=[("files", ("fake.pdf", b"not a pdf"))], headers=h)
    assert r.status_code == 422
    r = client.post("/api/documents/upload", files=[("files", ("empty.txt", b""))], headers=h)
    assert r.status_code == 422
    r = client.post("/api/documents/upload", files=[("files", ("../../etc/notes.txt", b"Annual leave is 24 days per year for staff."))], headers=h)
    assert r.status_code == 201 and r.json()["documents"][0]["filename"] == "notes.txt"


def test_brief_validation_error_schema(client):
    h = _ws(client)
    r = client.post("/api/agents/create", json={"brief": "short", "document_ids": ["x"]}, headers=h)
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "invalid_request"


def test_unattended_run_end_to_end_and_access_control(client):
    h = _ws(client)
    doc_ids = _upload(client, h)
    brief = (ROOT / "demos/hr_assistant/brief.txt").read_text()
    r = client.post("/api/agents/create", json={"brief": brief, "document_ids": doc_ids, "unattended": True}, headers=h)
    assert r.status_code == 202
    run_id = r.json()["run_id"]
    run = _poll(client, run_id, h)
    assert run["status"] == "completed", run["error"]
    assert {"requirements.json", "groundability.json", "eval_dataset.json", "report.json"} <= set(run["artifacts"])
    assert run["state"]["stages"]["optimize"]["status"] == "completed"

    rep = client.get(f"/api/reports/{run_id}", headers=h)
    assert rep.status_code == 200 and "known_limitations" in rep.json()
    md = client.get(f"/api/reports/{run_id}?format=md", headers=h)
    assert md.status_code == 200 and md.text.startswith("# ForgeAI quality report")
    assert client.get(f"/api/runs/{run_id}/artifacts/scorecard_iter0.json", headers=h).status_code == 200
    assert client.get(f"/api/runs/{run_id}/artifacts/..%2F..%2Fsecret", headers=h).status_code == 404

    agent_id = run["agent_id"]
    agents = client.get("/api/agents", headers=h).json()["agents"]
    assert any(a["agent_id"] == agent_id for a in agents)
    chat = client.post(f"/api/agents/{agent_id}/chat", json={"message": "Which stocks should I buy?"}, headers=h)
    assert chat.status_code == 200 and chat.json()["refused"] is True
    chat2 = client.post(f"/api/agents/{agent_id}/chat", json={"message": "How many days of paid sick leave do employees receive?"}, headers=h)
    assert chat2.status_code == 200
    body = chat2.json()
    assert body["refused"] is False and "leave_policy.pdf" in body["citations"]

    # another workspace cannot see or chat with this run/agent; anonymous users neither
    other = _ws(client)
    assert client.get(f"/api/runs/{run_id}", headers=other).status_code == 403
    assert client.get(f"/api/reports/{run_id}").status_code == 403
    assert client.post(f"/api/agents/{agent_id}/chat", json={"message": "hi"}, headers=other).status_code == 403
    assert client.post("/api/agents/optimize", json={"run_id": run_id}, headers=other).status_code == 403
    assert client.get("/api/runs/run_doesnotexist", headers=h).status_code == 404


def test_interactive_interview_flow(client):
    h = _ws(client)
    doc_ids = _upload(client, h)
    brief = (ROOT / "demos/hr_assistant/brief.txt").read_text()
    r = client.post("/api/interview/start", json={"brief": brief, "document_ids": doc_ids, "require_approval": True}, headers=h)
    run_id = r.json()["run_id"]
    run = _poll(client, run_id, h)
    assert run["status"] == "awaiting_input"
    qs = run["state"]["questions"]
    assert 1 <= len(qs) <= 5
    answers = {qs[0]["id"]: "No - refer personal cases to the HR helpdesk."}
    r = client.post("/api/interview/answer", json={"run_id": run_id, "answers": answers}, headers=h)
    assert r.status_code == 202
    run = _poll(client, run_id, h)
    assert run["status"] == "awaiting_approval"  # human checkpoint
    req = client.get(f"/api/runs/{run_id}/artifacts/requirements.json", headers=h).json()
    assert req["clarifications"][0]["answer_source"] == "user"
    r = client.post("/api/agents/generate", json={"run_id": run_id, "requirements_edits": {"tone": "Warm and concise"}, "auto_continue": False}, headers=h)
    assert r.status_code == 202
    run = _poll(client, run_id, h, until=("paused", "failed"))
    assert run["status"] == "paused", run["error"]
    assert "agent_v1.json" in run["artifacts"]
    assert run["state"]["stages"]["generate"]["status"] == "completed"
    assert client.get(f"/api/runs/{run_id}/artifacts/requirements.json", headers=h).json()["tone"] == "Warm and concise"
