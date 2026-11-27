"""End-to-end factory run on both demo document sets with a deterministic test double.

This verifies the plumbing of every module (interview -> requirements -> groundability ->
generation -> eval generation -> judging -> optimisation -> report -> runnable agent).
Model quality is NOT measured here; real-model runs are produced by scripts/run_demos.py.
"""

from __future__ import annotations

import pytest

from tests.conftest import ROOT, upload_demo


def _run(env, demo: str, heuristic_client):
    from app.pipeline.factory import Factory
    from app.storage.repository import Repository

    repo = Repository()
    ws, _ = repo.create_workspace("test")
    doc_ids = upload_demo(repo, ws, demo)
    brief = (ROOT / "demos" / demo / "brief.txt").read_text()
    run_id = repo.create_run(ws, brief, doc_ids, {"unattended": True})
    factory = Factory(repo, llm_factory=lambda: heuristic_client)
    report = factory.run_all(run_id)
    return repo, run_id, report


@pytest.mark.parametrize("demo", ["hr_assistant", "procurement_assistant"])
def test_full_pipeline(env, heuristic_client, demo):
    from app.core.llm.base import LLMClient
    from app.runner.runtime import AgentRuntime
    from app.schemas.agent import AgentDefinition
    from tests.fakes import HeuristicLLM

    repo, run_id, report = _run(env, demo, heuristic_client)
    run = repo.get_run(run_id, check_access=False)
    assert run["status"] == "completed", run["error"]

    # Module 1: interviewer asked <= 5 deduplicated questions and wrote requirements
    interview = repo.load_artifact(run_id, "interview.json")
    assert 0 < len(interview["questions"]) <= 5
    assert len({q["question"] for q in interview["questions"]}) == len(interview["questions"])
    req = repo.load_artifact(run_id, "requirements.json")
    for key in ("objective", "scope", "target_audience", "tone", "must_answer_topics", "must_refuse_topics"):
        assert req[key]
    assert "requirements.md" in repo.list_artifacts(run_id)

    # Module 2: the deliberately unsupported topic is flagged and moved to refusals
    ground = repo.load_artifact(run_id, "groundability.json")
    assert any("pension fund" in u for u in ground["unsupported"])
    assert any("pension fund" in t for t in req["must_refuse_topics"])

    # Module 3: valid definition; weather / datetime never attached; CSV tools only for CSV demo
    final = AgentDefinition.model_validate(report["final_agent_definition"])
    assert "weather" not in final.tool_names and "current_datetime" not in final.tool_names
    if demo == "hr_assistant":
        assert final.tool_names == []
    else:
        assert "csv_lookup" in final.tool_names

    # Module 4: >= 20 validated cases across the required categories
    ds = repo.load_artifact(run_id, "eval_dataset.json")
    cats = {c["category"] for c in ds["cases"]}
    assert len(ds["cases"]) >= 20
    assert {"answerable", "out_of_scope", "hallucination_probe"} <= cats
    assert all(c["expected_sources"] for c in ds["cases"] if not c["expect_refusal"])
    assert {"dev", "holdout"} == {c["split"] for c in ds["cases"]}

    # Module 5/6: scorecards per iteration, <= 3 iterations, every change logged
    hist = report["optimization_history"]
    assert len(hist["iterations"]) <= 3
    for it in hist["iterations"]:
        assert it["failed_test_ids"] is not None and it["root_cause_summary"] is not None
        for ch in it["changes"]:
            assert ch["reason"] and ch["target"]
    assert repo.has_artifact(run_id, "scorecard_iter0.json")

    # Module 7: honest report with limitations and measured scores
    assert report["scores"]["final_pass_rate"] == pytest.approx(report["scores"]["final_metrics"]["pass_rate"])
    assert report["known_limitations"]
    md = repo.load_artifact(run_id, "report.md", text=True)
    assert "Known limitations" in md

    # Module 8: the generic runner loads the produced definition and answers / refuses
    rt = AgentRuntime(final, LLMClient(HeuristicLLM()), repo.store)
    r = rt.ask("Which stocks should I buy with my bonus?")
    assert r.refused
    first_answerable = next(c for c in ds["cases"] if c["category"] == "answerable")
    r2 = rt.ask(first_answerable["question"])
    assert r2.retrieved
