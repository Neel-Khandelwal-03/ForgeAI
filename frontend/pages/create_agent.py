from __future__ import annotations

import time

import pandas as pd
import streamlit as st

from frontend.components import api, ui

ui.setup("Create Agent", "Describe the assistant you need in one paragraph and upload the documents it should know.")

ss = st.session_state
ss.setdefault("uploaded_docs", [])
ss.setdefault("create_run_id", None)

# ---- step 1: brief + documents ----------------------------------------------------------------
st.markdown("#### 1 · Brief")
brief = st.text_area("What should the assistant do, for whom, and what must it never do?", key="brief", height=130,
                     placeholder="e.g. I need an assistant that answers HR policy questions for shore staff - leave, attendance, benefits - and refers personal cases to HR.")
st.caption(f"{len(brief)} / 4000 characters")

st.markdown("#### 2 · Documents")
files = st.file_uploader("PDF, DOCX, TXT, MD or CSV (max 10 MB each)", type=["pdf", "docx", "txt", "md", "csv"], accept_multiple_files=True)
if files and st.button("Upload and inspect documents", type="secondary"):
    try:
        api.ensure_workspace()
        with st.spinner("Uploading and extracting text…"):
            res = api.post("/api/documents/upload", files=[("files", (f.name, f.getvalue())) for f in files], timeout=180)
        ss["uploaded_docs"] = res["documents"]
        for e in res["errors"]:
            st.warning(f"{e['filename']}: {e['error']}")
    except api.APIError as exc:
        ui.show_error(exc)

docs = ss["uploaded_docs"]
if docs:
    st.dataframe(pd.DataFrame([{
        "File": d["filename"], "Type": d["file_type"].upper(), "Size (KB)": round(d["size_bytes"] / 1024, 1),
        "Characters": d["profile"].get("n_chars"), "Sections / columns": len(d["profile"].get("csv_columns") or d["profile"].get("headings") or []),
        "Warnings": "; ".join(d["profile"].get("warnings") or []) or "-",
    } for d in docs]), use_container_width=True, hide_index=True)
    with st.expander("Document preview"):
        pick = st.selectbox("Document", [d["filename"] for d in docs])
        p = next(d for d in docs if d["filename"] == pick)["profile"]
        if p.get("csv_columns"):
            st.write(f"{p['csv_rows']} rows · columns: {', '.join(p['csv_columns'])}")
            st.dataframe(pd.DataFrame(p.get("csv_sample") or []), hide_index=True)
        else:
            if p.get("headings"):
                st.markdown(" ".join(f"<span class='fg-chip'>{h}</span>" for h in p["headings"][:20]), unsafe_allow_html=True)
            st.text(p.get("preview", "")[:1200])
else:
    ui.empty_state("No documents uploaded", "The factory only builds agents grounded in documents you provide.")

# ---- step 3: start -------------------------------------------------------------------------------------
st.markdown("#### 3 · Build")
mode = st.radio("How should the factory run?", ["Guided - answer up to 5 questions and approve the requirements", "Unattended - use default assumptions and run to the end"],
                horizontal=False)
ready = len(brief.strip()) >= 20 and bool(docs)
if st.button("Start interview" if mode.startswith("Guided") else "Build agent", type="primary", disabled=not ready):
    try:
        api.ensure_workspace()
        body = {"brief": brief.strip(), "document_ids": [d["doc_id"] for d in docs]}
        if mode.startswith("Guided"):
            r = api.post("/api/interview/start", json={**body, "require_approval": True})
        else:
            r = api.post("/api/agents/create", json={**body, "unattended": True})
            ss["run_id"] = r["run_id"]
            st.success("Factory run started. Follow it on the Agent Generation page.")
            time.sleep(0.6)
            st.switch_page("pages/generation.py")
        ss["create_run_id"] = r["run_id"]
        ss["run_id"] = r["run_id"]
    except api.APIError as exc:
        ui.show_error(exc)
if not ready:
    st.caption("Add a brief (20+ characters) and upload at least one document to continue.")

# ---- guided flow: questions -> requirements -> approval ---------------------------------------------------------
run_id = ss.get("create_run_id")
if run_id:
    st.divider()
    try:
        run = api.get(f"/api/runs/{run_id}")
    except api.APIError as exc:
        ui.show_error(exc)
        st.stop()
    st.markdown(f"Run `{run_id}` &nbsp; {ui.status_badge(run['status'])}", unsafe_allow_html=True)
    if run["status"] in ("queued", "running") or run["job_active"]:
        with st.spinner(run["state"]["events"][-1]["message"] if run["state"].get("events") else "Working…"):
            time.sleep(2)
        st.rerun()
    elif run["status"] == "failed":
        st.error(run["error"])
    elif run["status"] == "awaiting_input":
        st.markdown("#### The interviewer has questions")
        if run["state"].get("understood_purpose"):
            st.info(f"Understood purpose: {run['state']['understood_purpose']}")
        qs = run["state"].get("questions", [])
        with st.form("answers"):
            answers = {}
            for q in qs:
                answers[q["id"]] = st.text_input(f"{q['id']} · {q['question']}", help=f"Why: {q['why']}", placeholder=f"Default if blank: {q['default_assumption']}")
            if not qs:
                st.write("No questions needed - the brief and documents were clear.")
            if st.form_submit_button("Submit answers", type="primary"):
                try:
                    api.post("/api/interview/answer", json={"run_id": run_id, "answers": {k: v for k, v in answers.items() if v.strip()}})
                    st.rerun()
                except api.APIError as exc:
                    ui.show_error(exc)
    elif run["status"] == "awaiting_approval":
        g = run["state"].get("groundability_summary", {})
        st.markdown("#### Review the requirements")
        c = st.columns(3)
        c[0].markdown(ui.kpi("Groundability coverage", ui.pct(g.get("coverage")), "requirements supported by documents/tools"), unsafe_allow_html=True)
        c[1].markdown(ui.kpi("Unsupported", str(len(g.get("unsupported", []))), "will be refused, not guessed"), unsafe_allow_html=True)
        c[2].markdown(ui.kpi("Partially supported", str(len(g.get("partially_supported", []))), "answered with caveats"), unsafe_allow_html=True)
        if g.get("blocking"):
            st.error("The documents do not support any must-answer topic. Upload matching documents, or force generation (the agent will refuse most questions).")
        for w in g.get("warnings", [])[:8]:
            st.warning(w)
        req = api.artifact(run_id, "requirements.json")
        with st.form("approve"):
            name = st.text_input("Agent name", req["agent_name"])
            tone = st.text_input("Tone", req["tone"])
            audience = st.text_input("Target audience", req["target_audience"])
            answer_topics = st.text_area("Must-answer topics (one per line)", "\n".join(req["must_answer_topics"]))
            refuse_topics = st.text_area("Must-refuse topics (one per line)", "\n".join(req["must_refuse_topics"]))
            force = st.checkbox("Generate even though the groundability guard blocks", value=False) if g.get("blocking") else False
            with st.expander("Full requirements document"):
                st.markdown(api.artifact(run_id, "requirements.md"))
            if st.form_submit_button("Approve and generate agent", type="primary"):
                edits = {"agent_name": name, "tone": tone, "target_audience": audience,
                         "must_answer_topics": [t.strip() for t in answer_topics.splitlines() if t.strip()],
                         "must_refuse_topics": [t.strip() for t in refuse_topics.splitlines() if t.strip()]}
                try:
                    api.post("/api/agents/generate", json={"run_id": run_id, "requirements_edits": edits, "force": force, "auto_continue": True})
                    ss["create_run_id"] = None
                    st.switch_page("pages/generation.py")
                except api.APIError as exc:
                    ui.show_error(exc)
    else:
        st.success("This run is past the requirements stage.")
        if st.button("Open Agent Generation"):
            st.switch_page("pages/generation.py")
