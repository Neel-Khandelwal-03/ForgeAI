from __future__ import annotations

from collections import Counter

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from frontend.components import api, ui

ui.setup("Optimization", "The critic-optimizer loop: classify failures, apply targeted fixes, keep only what improves the dev score.")

run = ui.run_picker()
if not run:
    st.stop()
arts = set(run.get("artifacts", []))
if "optimization_log.json" not in arts:
    scores = run["state"].get("scores") or []
    if scores:
        st.info(f"Initial pass rate {ui.pct(scores[0]['pass_rate'])}. The optimizer has not logged an iteration yet.")
    else:
        ui.empty_state("No optimisation yet", "The loop starts after the initial evaluation.")
    st.stop()

log = api.artifact(run["run_id"], "optimization_log.json")
iters = log.get("iterations", [])
cards = {}
for a in arts:
    if a.startswith("scorecard_iter") and a.endswith(".json"):
        cards[int(a[len("scorecard_iter"):-5])] = None

ui.kpi_row([
    ("Iterations run", f"{len(iters)} / 3", log.get("stopped_reason") or "in progress"),
    ("Changes kept", str(sum(1 for i in iters if i["kept"])), f"{sum(1 for i in iters if not i['kept'] and i['changes'])} reverted"),
    ("Best agent version", f"v{log.get('best_version', 1)}", f"acceptance target {ui.pct(log.get('acceptance_pass_rate'))}"),
])

# Score trajectory (one y-axis: pass rate). Reverted iterations are shown as measured, not hidden.
x = ["initial"] + [f"iter {i['iteration']}" for i in iters if i.get("score_after") is not None]
overall = [iters[0]["score_before"] if iters else None] + [i["score_after"] for i in iters if i.get("score_after") is not None]
dev = [iters[0]["dev_before"] if iters else None] + [i["dev_after"] for i in iters if i.get("score_after") is not None]
hold = [iters[0]["holdout_before"] if iters else None] + [i["holdout_after"] for i in iters if i.get("score_after") is not None]
if iters:
    fig = go.Figure()
    for name, ys, color in (("Overall", overall, ui.SERIES[0]), ("Dev", dev, ui.SERIES[1]), ("Holdout", hold, ui.SERIES[2])):
        fig.add_scatter(x=x, y=ys, name=name, mode="lines+markers", line=dict(color=color, width=2), marker=dict(size=9, line=dict(color="white", width=2)),
                        hovertemplate=f"{name}: %{{y:.0%}}<extra></extra>")
    fig.add_hline(y=log.get("acceptance_pass_rate", 0.85), line_dash="dot", line_color=ui.MUTED, annotation_text="acceptance target", annotation_font_color=ui.MUTED)
    fig.update_yaxes(range=[0, 1.05])
    st.plotly_chart(ui.style_fig(fig.update_layout(title="Pass rate per iteration", hovermode="x unified")), use_container_width=True)

    counts = Counter()
    for i in iters:
        counts.update(i["category_counts"])
    cats = sorted({k for i in iters for k in i["category_counts"]})
    fig2 = go.Figure()
    for n, c in enumerate(cats):
        fig2.add_bar(name=c.replace("_", " "), x=[f"iter {i['iteration']}" for i in iters], y=[i["category_counts"].get(c, 0) for i in iters],
                     marker_color=ui.SERIES[n % len(ui.SERIES)], marker=dict(cornerradius=4), hovertemplate=f"{c}: %{{y}}<extra></extra>")
    fig2.update_layout(barmode="group", title="Diagnosed dev failures by category (before each iteration)")
    st.plotly_chart(ui.style_fig(fig2, y_pct=False), use_container_width=True)

st.markdown("##### Iteration history")
if not iters:
    st.write("No iterations - " + (log.get("stopped_reason") or ""))
for i in iters:
    verdict = "<span class='fg-badge fg-good'>✓ Kept</span>" if i["kept"] else ("<span class='fg-badge fg-bad'>↺ Reverted</span>" if i["changes"] else "<span class='fg-badge fg-neutral'>– No fix</span>")
    with st.container(border=True):
        st.markdown(f"**Iteration {i['iteration']}** &nbsp; {verdict} &nbsp; <span class='fg-muted'>v{i['agent_version_before']} → v{i['agent_version_after']} · "
                    f"{ui.pct(i['score_before'])} → {ui.pct(i.get('score_after'))} (dev {ui.pct(i.get('dev_before'))} → {ui.pct(i.get('dev_after'))}, "
                    f"holdout {ui.pct(i.get('holdout_before'))} → {ui.pct(i.get('holdout_after'))})</span>", unsafe_allow_html=True)
        st.markdown(f"**Root causes:** {i['root_cause_summary'] or '-'}  \n**Decision:** {i['decision']}")
        if i["changes"]:
            st.dataframe(pd.DataFrame([{"Target": c["target"], "Before": str(c["before"])[:60], "After": str(c["after"])[:120], "Why": c["reason"],
                                        "Addresses": ", ".join(c["addresses_categories"]), "Tests": ", ".join(c["addresses_tests"][:8])} for c in i["changes"]]),
                         hide_index=True, use_container_width=True)
        with st.expander("Failure diagnoses"):
            st.dataframe(pd.DataFrame([{"Test": f["test_id"], "Category": f["category"], "Subtype": f["subtype"], "Root cause": f["root_cause"]} for f in i["failures"]]),
                         hide_index=True, use_container_width=True)
