from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from frontend.components import api, ui

ui.setup("Evaluation", "Generated test cases, how the agent did on each, and why the judge decided what it did.")

run = ui.run_picker()
if not run:
    st.stop()
arts = set(run.get("artifacts", []))
if "eval_dataset.json" not in arts:
    ui.empty_state("No evaluation set yet", "The eval set is generated after the agent configuration.")
    st.stop()

ds = api.artifact(run["run_id"], "eval_dataset.json")
iters = sorted(int(a[len("scorecard_iter"):-5]) for a in arts if a.startswith("scorecard_iter") and a.endswith(".json"))
tab_cases, tab_results = st.tabs(["Generated test set", "Scorecards"])

with tab_cases:
    stats = ds.get("stats", {})
    ui.kpi_row([
        ("Test cases", str(len(ds["cases"])), f"minimum {stats.get('minimum', 20)} · {'met' if stats.get('meets_minimum') else 'NOT met'}"),
        ("Candidates generated", str(stats.get("generated_candidates", "–")), f"{sum(stats.get('rejected', {}).values())} rejected by validation"),
        ("Dev / holdout", f"{stats.get('by_split', {}).get('dev', 0)} / {stats.get('by_split', {}).get('holdout', 0)}", "holdout is never shown to the optimizer"),
    ])
    cats = stats.get("by_category", {})
    c1, c2 = st.columns([3, 2])
    with c1:
        fig = go.Figure(go.Bar(x=[k.replace("_", " ") for k in cats], y=list(cats.values()), marker_color=ui.SERIES[0], marker=dict(cornerradius=4),
                               text=list(cats.values()), textposition="outside", hovertemplate="%{x}: %{y} cases<extra></extra>"))
        st.plotly_chart(ui.style_fig(fig.update_layout(title="Cases per category"), y_pct=False), use_container_width=True)
    with c2:
        st.markdown("**Why candidates were rejected**")
        rej = stats.get("rejected", {})
        if rej:
            st.dataframe(pd.DataFrame([{"Reason": k, "Count": v} for k, v in sorted(rej.items(), key=lambda x: -x[1])]), hide_index=True, use_container_width=True)
        else:
            st.caption("No candidates were rejected.")
    pick = st.multiselect("Filter categories", sorted(cats), default=sorted(cats))
    rows = [{"ID": c["test_id"], "Category": c["category"], "Split": c["split"], "Question": c["question"],
             "Expected": "refuse" if c["expect_refusal"] else c["expected_behavior"], "Key facts": " | ".join(c["key_facts"]),
             "Sources": ", ".join(c["expected_sources"]), "Evidence verified": "✓" if c["validation"]["evidence_verified"] else "–"}
            for c in ds["cases"] if c["category"] in pick]
    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True, height=420)

with tab_results:
    if not iters:
        ui.empty_state("Not evaluated yet", "Scorecards appear once the agent has been run against the test set.")
        st.stop()
    it = st.select_slider("Iteration", options=iters, value=iters[-1], format_func=lambda i: "initial" if i == 0 else f"iteration {i}")
    card = api.artifact(run["run_id"], f"scorecard_iter{it}.json")
    m = card["metrics"]
    ui.kpi_row([
        ("Pass rate", ui.pct(m.get("pass_rate")), f"{m.get('passed')}/{m.get('n')} cases · agent v{card['agent_version']}"),
        ("Correctness", f"{m.get('correctness', 0):.2f}", "key facts present"),
        ("Grounding", f"{m.get('grounding', 0):.2f}", "claims supported by evidence"),
        ("Citation", f"{m.get('citation', 0):.2f}", "right sources, none fabricated"),
        ("Hallucination rate", ui.pct(m.get("hallucination_rate")), "lower is better"),
    ])
    sanity = card.get("judge_sanity") or {}
    if sanity.get("agreement") is not None:
        (st.success if sanity.get("trustworthy") else st.warning)(
            f"Judge calibration: {ui.pct(sanity['agreement'])} agreement on sanity probes (gold answers must pass; wrong and verbose-wrong answers must fail).")
    c1, c2 = st.columns(2)
    with c1:
        st.plotly_chart(ui.category_bar(card["by_category"]), use_container_width=True)
    with c2:
        splits = card.get("by_split", {})
        fig = go.Figure(go.Bar(x=list(splits), y=[v["pass_rate"] for v in splits.values()], marker_color=[ui.SERIES[0], ui.SERIES[2]][: len(splits)],
                               marker=dict(cornerradius=4), text=[f"{int(v['passed'])}/{int(v['n'])}" for v in splits.values()], textposition="outside",
                               hovertemplate="%{x}: %{y:.0%}<extra></extra>"))
        fig.update_yaxes(range=[0, 1.12])
        st.plotly_chart(ui.style_fig(fig.update_layout(title="Dev vs holdout pass rate")), use_container_width=True)
    show = st.radio("Show", ["All", "Failed only", "Passed only"], horizontal=True)
    results = [r for r in card["results"] if show == "All" or (show == "Failed only") != r["passed"]]
    def _res(r):
        return "– Not evaluated" if r.get("infra_error") else ("✓ Pass" if r["passed"] else "✕ Fail")

    if m.get("infra_errors"):
        st.warning(f"{m['infra_errors']} case(s) could not be evaluated because the LLM provider failed (rate limit/quota). They are excluded from these scores.")
    table = pd.DataFrame([{"ID": r["test_id"], "Result": _res(r), "Category": r["category"], "Question": r["question"][:90],
                           "Correct": r["correctness_score"], "Ground": r["grounding_score"], "Cite": r["citation_score"], "Refusal": r["refusal_score"],
                           "Halluc.": "yes" if r["hallucination"] else "no"} for r in results])
    st.dataframe(table, hide_index=True, use_container_width=True,
                 column_config={k: st.column_config.ProgressColumn(k, min_value=0, max_value=1, format="%.2f") for k in ("Correct", "Ground", "Cite")})
    st.markdown("##### Case details")
    for r in results:
        with st.expander(f"{'–' if r.get('infra_error') else ('✓' if r['passed'] else '✕')} {r['test_id']} · {r['category']} · {r['question'][:100]}"):
            st.markdown(ui.pass_badge(r["passed"]) + f" &nbsp; <span class='fg-muted'>{r['explanation']}</span>", unsafe_allow_html=True)
            a, b = st.columns(2)
            a.markdown("**Agent answer**")
            a.write(r["actual_answer"])
            a.caption(f"Cited: {', '.join(r['citations']) or 'nothing'} · retrieved: {', '.join(r['retrieved_sources'][:5]) or 'nothing'} · tools: {', '.join(r['tools_used']) or 'none'}")
            b.markdown("**Expected**")
            b.write(r["expected_answer"] or ("Decline" if r["expect_refusal"] else ""))
            b.caption(f"Expected sources: {', '.join(r['expected_sources']) or '-'}")
            if r["fact_verdicts"]:
                st.dataframe(pd.DataFrame(r["fact_verdicts"]), hide_index=True, use_container_width=True)
            if r["unsupported_claims"]:
                st.markdown("**Unsupported claims:** " + "; ".join(r["unsupported_claims"]))
            if r["failure_reasons"]:
                st.markdown("**Failure reasons:** " + "; ".join(r["failure_reasons"]))
