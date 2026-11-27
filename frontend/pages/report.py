from __future__ import annotations

import json

import pandas as pd
import streamlit as st

from frontend.components import api, ui

ui.setup("Final Report", "Measured results, remaining failures and known limitations - reported as they are.")

run = ui.run_picker(require=("completed",))
if not run:
    st.stop()
if "report.json" not in set(run.get("artifacts", [])):
    ui.empty_state("Report not ready", "The report is written after the optimisation loop finishes.")
    st.stop()

rep = api.get(f"/api/reports/{run['run_id']}")
md = api.get(f"/api/reports/{run['run_id']}?format=md")
s = rep["scores"]
fd = rep["final_agent_definition"]

d1, d2, _ = st.columns([1, 1, 3])
d1.download_button("⬇ JSON report", json.dumps(rep, indent=2), file_name=f"forgeai_report_{run['run_id']}.json", mime="application/json", use_container_width=True)
d2.download_button("⬇ Markdown report", md, file_name=f"forgeai_report_{run['run_id']}.md", mime="text/markdown", use_container_width=True)

ui.kpi_row([
    ("Final pass rate", ui.pct(s["final_pass_rate"]), f"initial {ui.pct(s['initial_pass_rate'])}"),
    ("Holdout pass rate", ui.pct(s["final_by_split"].get("holdout", {}).get("pass_rate")), "never seen by the optimizer"),
    ("Cases", str(rep["eval_dataset_stats"].get("accepted")), f"{len(rep['failed_cases'])} still failing"),
    ("Agent", f"v{fd['version']}", ", ".join(t["name"] for t in fd["tools"]) or "no tools"),
])
st.caption(f"Stopped because: {rep['optimization_history']['stopped_reason']}")

c1, c2 = st.columns([3, 2])
with c1:
    st.plotly_chart(ui.category_bar(s["final_by_category"], "Final pass rate by category"), use_container_width=True)
with c2:
    st.markdown("##### Known limitations")
    for lim in rep["known_limitations"]:
        st.markdown(f"- {lim}")

st.markdown("##### Remaining failures")
if rep["failed_cases"]:
    st.dataframe(pd.DataFrame([{"Test": f["test_id"], "Category": f["category"], "Question": f["question"],
                                "Diagnosis": f"{(f['diagnosis'] or {}).get('category', '-')} / {(f['diagnosis'] or {}).get('subtype', '-')}",
                                "Reasons": "; ".join(f["reasons"])} for f in rep["failed_cases"]]), hide_index=True, use_container_width=True)
else:
    st.success("No failing cases on the generated set (this is evidence, not proof).")

st.markdown("##### Agent configuration")
a, b = st.columns(2)
with a:
    st.markdown(f"**{fd['name']}** - {fd['description']}")
    st.markdown("**Tools:** " + (" ".join(f"<span class='fg-chip'>{t['name']}</span>" for t in fd["tools"]) or "none"), unsafe_allow_html=True)
    for t in fd["tools"]:
        st.caption(f"{t['name']}: {t['reason']}")
    st.json({"retrieval": fd["retrieval"], "chunking": fd["knowledge_base"]["chunking"], "embedding": fd["knowledge_base"]["embedding"]}, expanded=False)
    st.markdown("**Tool selection decisions**")
    st.dataframe(pd.DataFrame([{"Tool": d["tool"], "Attached": "✓" if d.get("final") else "✕", "Reason": d.get("reason", "")} for d in rep["tool_decisions"]]),
                 hide_index=True, use_container_width=True)
with b:
    st.markdown("**System prompt (final)**")
    st.code(fd["system_prompt"], language=None)
    st.markdown("**Changelog:** " + " · ".join(fd["changelog"]))

with st.expander("Full Markdown report"):
    st.markdown(md)
with st.expander("Final agent definition (JSON)"):
    st.json(fd, expanded=False)
