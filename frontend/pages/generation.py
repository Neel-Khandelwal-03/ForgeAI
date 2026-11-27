from __future__ import annotations

from datetime import datetime

import streamlit as st

from frontend.components import api, ui

ui.setup("Agent Generation", "Watch the factory work, stage by stage. Everything shown here is read from the live run state.")

PIPELINE = [
    ("inspect", "Document inspection", "Extract text, sections and tables from every document"),
    ("requirements", "Requirements analysis", "Interview (≤ 5 questions) and structured requirements"),
    ("groundability", "Groundability checking", "Flag requirements the documents cannot support"),
    ("generate", "Agent configuration", "System prompt, retrieval, chunking, tool selection, output contract"),
    ("eval_generate", "Evaluation generation", "≥ 20 validated test cases from the documents"),
    ("evaluate", "Agent evaluation", "Run every case, judge, calibrate the judge"),
    ("optimize", "Optimization", "Diagnose failures, targeted fixes, ≤ 3 iterations, honest report"),
]
ICON = {"completed": "✓", "running": "◐", "failed": "✕"}

run = ui.run_picker()
if not run:
    st.stop()
run_id = run["run_id"]


def _dur(entry: dict) -> str:
    try:
        a = datetime.fromisoformat(entry["started_at"])
        b = datetime.fromisoformat(entry["updated_at"])
        return f"{(b - a).total_seconds():.0f}s"
    except Exception:
        return ""


@st.fragment(run_every=3)
def live():
    try:
        r = api.get(f"/api/runs/{run_id}")
    except api.APIError as exc:
        ui.show_error(exc)
        return
    stages = r["state"].get("stages", {})
    if "interview" in stages and "requirements" not in stages:
        stages["requirements"] = stages["interview"]
    done = sum(1 for k, *_ in PIPELINE if stages.get(k, {}).get("status") == "completed")
    st.markdown(f"{ui.status_badge(r['status'])} &nbsp; <span class='fg-muted'>current stage: <b>{r['stage']}</b> · "
                f"updated {(r['updated_at'] or '')[11:19]} UTC</span>", unsafe_allow_html=True)
    st.progress(done / len(PIPELINE), text=f"{done} of {len(PIPELINE)} stages complete")
    left, right = st.columns([3, 2])
    with left:
        for key, title, desc in PIPELINE:
            e = stages.get(key, {})
            s = e.get("status", "pending")
            detail = e.get("detail") or desc
            st.markdown(f"<div class='fg-stage'><div class='dot s-{s if s in ICON else 'pending'}'>{ICON.get(s, '·')}</div>"
                        f"<div><div class='name'>{title} <span class='fg-muted'>{_dur(e) if s == 'completed' else ''}</span></div>"
                        f"<div class='detail'>{detail}</div></div></div>", unsafe_allow_html=True)
    with right:
        summ = r["state"].get("summary") or {}
        scores = r["state"].get("scores") or []
        if scores:
            st.markdown(ui.kpi("Pass rate", ui.pct(scores[-1].get("pass_rate")), f"initial {ui.pct(scores[0].get('pass_rate'))} · {len(scores) - 1} iteration(s)"), unsafe_allow_html=True)
        g = r["state"].get("groundability_summary")
        if g:
            st.markdown(ui.kpi("Groundability coverage", ui.pct(g.get("coverage")), f"{len(g.get('unsupported', []))} unsupported topic(s) flagged"), unsafe_allow_html=True)
        usage = r["state"].get("usage") or {}
        if usage:
            st.markdown(ui.kpi("LLM usage", f"{usage.get('calls', 0)} calls", f"{usage.get('total_tokens', 0):,} tokens · {usage.get('latency_s', 0):.0f}s model time"), unsafe_allow_html=True)
        if r["error"]:
            st.error(r["error"])
        if r["status"] == "awaiting_input":
            st.warning("The interviewer is waiting for answers on the Create Agent page.")
        if r["status"] == "awaiting_approval":
            st.warning("Requirements are waiting for approval on the Create Agent page.")
        if summ:
            st.success(f"Finished: {summ.get('agent_name')} - stopped because {summ.get('stopped_reason')}")
    st.markdown("##### Activity log")
    events = r["state"].get("events", [])[-60:]
    lines = "".join(f"<div>{e['at'][11:19]}  {e['message']}</div>" for e in reversed(events)) or "<div>No events yet.</div>"
    st.markdown(f"<div class='fg-log'>{lines}</div>", unsafe_allow_html=True)


live()

# Resume controls for runs that stopped between stages (e.g. after a server restart).
if run["status"] in ("paused", "interrupted", "failed") and run["workspace_id"] != "ws_public_demo":
    st.divider()
    st.markdown("##### Resume")
    arts = set(run.get("artifacts", []))
    c = st.columns(3)
    try:
        if "agent_v1.json" in arts and "eval_dataset.json" not in arts and c[0].button("Generate evaluation set"):
            api.post("/api/evaluations/generate", json={"run_id": run_id})
        if "eval_dataset.json" in arts and "scorecard_iter0.json" not in arts and c[1].button("Run evaluation"):
            api.post("/api/evaluations/run", json={"run_id": run_id})
        if "scorecard_iter0.json" in arts and "report.json" not in arts and c[2].button("Run optimizer"):
            api.post("/api/agents/optimize", json={"run_id": run_id})
    except api.APIError as exc:
        ui.show_error(exc)
