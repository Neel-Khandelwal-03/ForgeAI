"""Load committed demo artifacts (demos/*/artifacts) into a database + object store,
so a fresh deployment shows the demo agents, reports and scorecards without re-running
the factory. Documents are re-uploaded from demos/*/documents with their original ids.

    python run.py import-demos
"""

from __future__ import annotations

import json
from pathlib import Path

from app.ingestion.extract import detect_file_type, extract, profile
from app.storage.db import DocumentRow, RunRow, session_scope
from app.storage.repository import Repository


def import_demo(repo: Repository, demo_dir: Path, skip_existing: bool = False) -> str | None:
    art = demo_dir / "artifacts"
    if not (art / "agent_final.json").exists() or not (art / "report.json").exists():
        print(f"  {demo_dir.name}: no completed artifacts yet (run scripts/run_demos.py first)")
        return None
    meta = json.loads((art / "run_meta.json").read_text()) if (art / "run_meta.json").exists() else {}
    final = json.loads((art / "agent_final.json").read_text())
    run_id = meta.get("run_id") or final.get("factory_run_id")
    ws = repo.ensure_public_workspace()
    if skip_existing:
        with session_scope() as s:
            if s.get(RunRow, run_id) is not None:
                return None
    docs_dir = demo_dir / "documents"
    doc_ids = []
    for ref in final["knowledge_base"]["documents"]:
        path = docs_dir / ref["filename"]
        data = path.read_bytes()
        repo.store.put_bytes(ref["storage_key"], data)  # same key the definition references
        with session_scope() as s:
            if s.get(DocumentRow, ref["doc_id"]) is None:
                ext = extract(ref["doc_id"], ref["filename"], data)
                s.add(DocumentRow(id=ref["doc_id"], workspace_id=ws, filename=ref["filename"], file_type=detect_file_type(ref["filename"], data),
                                  size_bytes=len(data), sha256=ref["sha256"], storage_key=ref["storage_key"],
                                  profile=profile(ext, len(data), data).model_dump()))
        doc_ids.append(ref["doc_id"])
    report = json.loads((art / "report.json").read_text())
    with session_scope() as s:
        if s.get(RunRow, run_id) is None:
            sc = report["scores"]
            s.add(RunRow(id=run_id, workspace_id=ws, status="completed", stage="report", brief=report["brief"], document_ids=doc_ids,
                         options={"imported": True}, agent_id=final["agent_id"], final_score=sc["final_pass_rate"],
                         state={"events": meta.get("events", [])[-50:], "stages": {k: {"status": "completed"} for k in
                                ["inspect", "interview", "requirements", "groundability", "generate", "eval_generate", "evaluate", "optimize", "report"]},
                                "summary": {"initial_pass_rate": sc["initial_pass_rate"], "final_pass_rate": sc["final_pass_rate"],
                                            "agent_name": final["name"], "iterations": len(report["optimization_history"]["iterations"]),
                                            "stopped_reason": report["optimization_history"]["stopped_reason"], "tools": [t["name"] for t in final["tools"]]},
                                "scores": [{"iteration": x["iteration"], "pass_rate": x["pass_rate"], "dev": x["dev"], "holdout": x["holdout"]} for x in sc["per_iteration"]],
                                "usage": meta.get("usage"), "agent_name": final["name"]}))
    for f in sorted(art.iterdir()):
        if f.suffix == ".json" and f.name != "run_meta.json":
            repo.save_artifact(run_id, f.name, json.loads(f.read_text(encoding="utf-8")))
        elif f.suffix == ".md":
            repo.save_artifact(run_id, f.name, f.read_text(encoding="utf-8"), text=True)
    repo.save_agent(ws, final, run_id=run_id, status="ready", final_score=report["scores"]["final_pass_rate"], reassign=True)
    print(f"  {demo_dir.name}: imported run {run_id}, agent {final['agent_id']} ({final['name']})")
    return run_id


def import_all(root: Path, skip_existing: bool = False) -> list[str]:
    repo = Repository()
    out = []
    if not root.exists():
        return out
    for d in sorted(p for p in root.iterdir() if p.is_dir()):
        rid = import_demo(repo, d, skip_existing)
        if rid:
            out.append(rid)
    if not out and not skip_existing:
        print("Nothing imported.")
    return out
