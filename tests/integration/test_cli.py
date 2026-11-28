"""CLI: unattended factory run, artifact export, chat and demo import (test double model)."""

from __future__ import annotations

import json

from tests.conftest import ROOT


def test_cli_factory_export_chat_and_import(env, monkeypatch, capsys):
    from app.core.llm.base import LLMClient
    from app import cli
    import app.core.llm.providers as providers
    import app.pipeline.factory as factory_mod
    from tests.fakes import HeuristicLLM

    monkeypatch.setattr(factory_mod, "build_client", lambda settings=None: LLMClient(HeuristicLLM()))
    monkeypatch.setattr(providers, "build_client", lambda settings=None: LLMClient(HeuristicLLM()))
    out = env / "export"
    out.mkdir()
    (out / "scorecard_iter2.json").write_text("{}")  # stale file from an older run
    (out / "notes_by_user.txt").write_text("keep me")
    rc = cli.main(["factory", "--brief-file", str(ROOT / "demos/hr_assistant/brief.txt"), "--docs", str(ROOT / "demos/hr_assistant/documents"), "--out", str(out)])
    assert rc == 0
    for name in ["requirements.json", "requirements.md", "groundability.json", "agent_v1.json", "agent_final.json", "eval_dataset.json",
                 "scorecard_iter0.json", "optimization_log.json", "report.json", "report.md", "run_meta.json", "brief.txt"]:
        assert (out / name).exists(), name
    assert "Pass rate" in capsys.readouterr().out
    assert (out / "notes_by_user.txt").exists()
    import json as _j
    if not (out / "scorecard_iter2.md").exists():  # the stale file was removed, not merged with this run
        assert not (out / "scorecard_iter2.json").exists() or _j.loads((out / "scorecard_iter2.json").read_text()) != {}

    rc = cli.main(["chat", "--agent-file", str(out / "agent_final.json"), "--question", "How many days of paid sick leave do employees receive?"])
    assert rc == 0
    printed = capsys.readouterr().out
    assert "sources: leave_policy.pdf" in printed

    # import-demos from an exported folder layout
    demo_root = env / "demos_copy"
    (demo_root / "hr").mkdir(parents=True)
    import shutil
    shutil.copytree(out, demo_root / "hr" / "artifacts")
    shutil.copytree(ROOT / "demos/hr_assistant/documents", demo_root / "hr" / "documents")
    from scripts.import_demos import import_all
    ids = import_all(demo_root)
    assert len(ids) == 1
    from app.storage.repository import Repository
    agents = Repository().list_agents(None)
    final = json.loads((out / "agent_final.json").read_text())
    assert any(a["agent_id"] == final["agent_id"] for a in agents)
