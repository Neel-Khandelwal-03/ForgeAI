"""Command-line interface.

    python run.py factory --brief-file brief.txt --docs ./folder [--interactive] [--out ./artifacts]
    python run.py chat --agent-file artifacts/agent_final.json      (or --agent-id agent_...)
    python run.py serve                                              (FastAPI backend)
    python run.py import-demos                                       (load committed demo artifacts)

``factory`` without --interactive runs unattended: interview questions are answered with
their default assumptions, which are recorded as such in the requirements document.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from app.core.config import get_settings
from app.core.logging import configure_logging

ARTIFACTS = ["documents.json", "interview.json", "requirements.json", "requirements.md", "groundability.json", "groundability.md",
             "agent_v1.json", "generation_notes.json", "eval_dataset.json", "optimization_log.json", "agent_final.json", "report.json", "report.md"]


def _boot():
    s = get_settings()
    configure_logging(s.LOG_LEVEL)
    from app.storage.db import init_db

    init_db(s)
    return s


def upload_folder(repo, workspace_id: str, paths: list[Path]) -> list[str]:
    from app.core.errors import DocumentError
    from app.ingestion.extract import ALLOWED_EXTENSIONS, detect_file_type, extract, profile, sanitize_filename

    files: list[Path] = []
    for p in paths:
        files += sorted(x for x in p.rglob("*") if x.is_file()) if p.is_dir() else [p]
    ids = []
    for f in files:
        if f.suffix.lower() not in ALLOWED_EXTENSIONS:
            print(f"  skipping {f.name} (unsupported type)")
            continue
        data = f.read_bytes()
        name = sanitize_filename(f.name)
        try:
            ftype = detect_file_type(name, data)
            ext = extract("pending", name, data)
        except DocumentError as exc:
            print(f"  skipping {f.name}: {exc.message}")
            continue
        rec = repo.save_document(workspace_id, name, ftype, data, profile(ext, len(data), data).model_dump())
        ids.append(rec["doc_id"])
        print(f"  + {name} ({ftype}, {len(data):,} bytes)")
    if not ids:
        raise SystemExit("No readable documents found.")
    return ids


def _is_managed_artifact(name: str) -> bool:
    return (name in ARTIFACTS or name in ("run_meta.json", "brief.txt")
            or (name.startswith(("scorecard_iter", "agent_v")) and name.endswith((".json", ".md"))))


def export_run(repo, run_id: str, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    # Remove a previous export first so files from an older run (e.g. scorecard_iter2.json) never mix in.
    for old in out.iterdir():
        if old.is_file() and _is_managed_artifact(old.name):
            old.unlink()
    names = set(ARTIFACTS) | set(repo.list_artifacts(run_id))
    for name in sorted(names):
        if not repo.has_artifact(run_id, name):
            continue
        if name.endswith(".md"):
            (out / name).write_text(repo.load_artifact(run_id, name, text=True), encoding="utf-8")
        else:
            (out / name).write_text(json.dumps(repo.load_artifact(run_id, name), indent=2, ensure_ascii=False), encoding="utf-8")
    run = repo.get_run(run_id, check_access=False)
    (out / "brief.txt").write_text(run["brief"], encoding="utf-8")
    s = get_settings()
    meta = {"run_id": run_id, "status": run["status"], "final_score": run["final_score"], "created_at": run["created_at"],
            "updated_at": run["updated_at"], "llm_provider": s.LLM_PROVIDER, "llm_model": s.LLM_MODEL, "judge_model": s.judge_model,
            "embedding_provider": s.EMBEDDING_PROVIDER, "embedding_model": s.EMBEDDING_MODEL, "usage": (run["state"] or {}).get("usage"),
            "events": (run["state"] or {}).get("events", [])}
    (out / "run_meta.json").write_text(json.dumps(meta, indent=2, default=str), encoding="utf-8")
    print(f"Artifacts exported to {out}")


def cmd_factory(args) -> int:
    _boot()
    from app.pipeline.factory import Factory
    from app.storage.repository import PUBLIC_WORKSPACE_ID, Repository

    repo = Repository()
    if args.public:
        ws = repo.ensure_public_workspace()
    else:
        ws, token = repo.create_workspace("cli")
        print(f"Workspace {ws} (API token: {ws}.{token})")
    brief = Path(args.brief_file).read_text(encoding="utf-8").strip() if args.brief_file else (args.brief or "").strip()
    if len(brief) < 20:
        raise SystemExit("Provide a brief of at least 20 characters (--brief or --brief-file).")
    print("Uploading documents:")
    doc_ids = upload_folder(repo, ws, [Path(p) for p in args.docs])
    run_id = repo.create_run(ws, brief, doc_ids, {"unattended": not args.interactive, "require_approval": args.require_approval, "source": "cli"})
    print(f"Run {run_id} started{' (public demo workspace)' if ws == PUBLIC_WORKSPACE_ID else ''}\n")
    factory = Factory(repo)
    started = time.time()

    factory.stage_interview(run_id)
    ask = None
    if args.interactive:
        def ask(q):
            print(f"\n[{q.id}] {q.question}\n    (why: {q.why})\n    default if blank: {q.default_assumption}")
            return input("    your answer > ").strip()
    _, ground = factory.stage_requirements(run_id, None, ask)
    print("\n" + repo.load_artifact(run_id, "groundability.md", text=True)[:3000])
    if ground.blocking and not args.force:
        print("\nSTOPPED: the documents do not support the brief. Re-run with --force to generate anyway.")
        export_run(repo, run_id, Path(args.out or f"runs/{run_id}"))
        return 2
    if args.require_approval:
        print("\n" + repo.load_artifact(run_id, "requirements.md", text=True))
        if input("Approve these requirements and generate the agent? [y/N] ").strip().lower() != "y":
            print("Stopped before generation (requirements not approved).")
            return 1
        factory.approve_requirements(run_id, None)
    factory.run_all(run_id, start_at="generate", force=args.force)
    rep = repo.load_artifact(run_id, "report.json")
    s = rep["scores"]
    print(f"\nDone in {time.time() - started:.0f}s. Agent: {rep['final_agent_definition']['name']} "
          f"(tools: {', '.join(t['name'] for t in rep['final_agent_definition']['tools']) or 'none'})")
    print(f"Pass rate: initial {s['initial_pass_rate']:.0%} -> final {s['final_pass_rate']:.0%} "
          f"after {len(rep['optimization_history']['iterations'])} iteration(s); stopped: {rep['optimization_history']['stopped_reason']}")
    for lim in rep["known_limitations"][:6]:
        print(f"  - {lim}")
    export_run(repo, run_id, Path(args.out or f"runs/{run_id}"))
    print(f"Chat with it: python run.py chat --agent-id {rep['final_agent_definition']['agent_id']}")
    return 0


def cmd_chat(args) -> int:
    _boot()
    from app.core.llm.providers import build_client
    from app.runner.runtime import AgentRuntime
    from app.storage.repository import Repository

    repo = Repository()
    if args.agent_file:
        definition = json.loads(Path(args.agent_file).read_text(encoding="utf-8"))
    else:
        definition = repo.get_agent(args.agent_id, None, check_access=False)["definition"] if args.agent_id else None
    if not definition:
        raise SystemExit("Pass --agent-file or --agent-id")
    rt = AgentRuntime(definition, build_client(), repo.store)
    d = rt.definition
    print(f"{d.name} v{d.version} - tools: {', '.join(d.tool_names) or 'none'} - documents: {', '.join(rt.doc_names)}")
    print("Type a question (empty line or 'exit' to quit).\n")
    history: list[dict] = []
    questions = [args.question] if args.question else None
    while True:
        q = questions.pop(0) if questions else (None if args.question else input("you > ").strip())
        if not q or q.lower() in ("exit", "quit"):
            return 0
        r = rt.ask(q, history)
        tag = " [declined]" if r.refused else ""
        print(f"\n{d.name}{tag}: {r.answer}")
        if r.citations:
            print(f"  sources: {', '.join(r.citations)}")
        if r.tools_used:
            print("  tools: " + "; ".join(f"{t.name}({json.dumps(t.args)})" for t in r.tools_used))
        if r.invalid_citations:
            print(f"  ! unverified citations removed: {', '.join(r.invalid_citations)}")
        print()
        history += [{"role": "user", "content": q}, {"role": "assistant", "content": r.answer}]


def cmd_serve(args) -> int:
    import uvicorn

    s = get_settings()
    uvicorn.run("app.main:app", host="0.0.0.0", port=args.port or s.PORT, reload=args.reload)
    return 0


def cmd_import_demos(args) -> int:
    _boot()
    from scripts.import_demos import import_all

    import_all(Path(args.root))
    return 0


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):  # Windows consoles: never crash on symbols like ✓
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    p = argparse.ArgumentParser(prog="forgeai", description="ForgeAI - the agent that builds agents")
    sub = p.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("factory", help="build, evaluate and optimise an agent from a brief + documents")
    f.add_argument("--brief")
    f.add_argument("--brief-file")
    f.add_argument("--docs", nargs="+", required=True, help="document folder(s) or files")
    f.add_argument("--interactive", action="store_true", help="answer the interviewer's questions in the terminal")
    f.add_argument("--require-approval", action="store_true", help="show requirements and ask before generating")
    f.add_argument("--force", action="store_true", help="generate even if the groundability guard blocks")
    f.add_argument("--public", action="store_true", help="store the run in the public demo workspace")
    f.add_argument("--out", help="export artifacts to this folder")
    f.set_defaults(fn=cmd_factory)
    c = sub.add_parser("chat", help="chat with a generated agent")
    c.add_argument("--agent-file")
    c.add_argument("--agent-id")
    c.add_argument("--question", help="ask one question and exit")
    c.set_defaults(fn=cmd_chat)
    s = sub.add_parser("serve", help="run the FastAPI backend")
    s.add_argument("--port", type=int)
    s.add_argument("--reload", action="store_true")
    s.set_defaults(fn=cmd_serve)
    i = sub.add_parser("import-demos", help="load committed demo artifacts into the database (public workspace)")
    i.add_argument("--root", default="demos")
    i.set_defaults(fn=cmd_import_demos)
    args = p.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
